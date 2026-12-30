"""Unit and CLI tests for DevSweep v0.6.0 features."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from devsweep.cli import app
from devsweep.models import (
    CacheCategory,
    DockerResource,
    DockerResourceType,
    FolderType,
    GlobalCacheItem,
)
from devsweep.scanner import classify_folder

runner = CliRunner()


@pytest.mark.bare_names
def test_summary_only_and_exclude_type_cli(tmp_path: Path) -> None:
    """Verify `--summary-only` hides the table and `--exclude-type` omits specified categories."""
    nm = tmp_path / "web" / "node_modules"
    venv = tmp_path / "api" / ".venv"
    nm.mkdir(parents=True)
    venv.mkdir(parents=True)
    (nm / "a.js").write_bytes(b"a" * 1024)
    (venv / "pyvenv.cfg").write_bytes(b"v" * 512)

    summary_res = runner.invoke(app, ["scan", str(tmp_path), "--summary-only", "--no-color"])
    assert summary_res.exit_code == 0
    assert "Folders found: 2" in summary_res.stdout
    assert "Cleanable Developer Folders" not in summary_res.stdout

    excl_res = runner.invoke(app, ["scan", str(tmp_path), "--exclude-type", "venv", "--json"])
    assert excl_res.exit_code == 0
    payload = json.loads(excl_res.stdout)
    assert payload["count"] == 1
    assert payload["items"][0]["folder_type"] == "node_modules"


@pytest.mark.bare_names
def test_vite_and_expo_cache_detection(tmp_path: Path) -> None:
    """Verify `.vite` and `.expo` directories are detected cleanly."""
    vite_dir = tmp_path / "frontend" / ".vite"
    expo_dir = tmp_path / "mobile" / ".expo"
    vite_dir.mkdir(parents=True)
    expo_dir.mkdir(parents=True)

    assert classify_folder(vite_dir) == FolderType.VITE
    assert classify_folder(expo_dir) == FolderType.EXPO


@pytest.mark.bare_names
def test_unified_output_json_for_audit_docker_and_global(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify `--json --output FILE` works on audit, docker scan, and global scan."""
    nm = tmp_path / "app" / "node_modules"
    nm.mkdir(parents=True)
    (nm / "x.js").write_bytes(b"x" * 256)

    fake_cache = GlobalCacheItem(
        cache_id="uv",
        name="uv Cache",
        category=CacheCategory.PACKAGE_MANAGER,
        path=tmp_path / "uv",
        size_bytes=512,
        description="uv cache",
    )
    fake_docker = DockerResource("img1", "dangling", DockerResourceType.IMAGE, 1024)

    monkeypatch.setattr("devsweep.cli.scan_global_caches", lambda **_: [fake_cache])
    monkeypatch.setattr("devsweep.cli.check_docker_available", lambda: (True, None))
    monkeypatch.setattr("devsweep.cli.scan_docker_resources", lambda: [fake_docker])

    audit_out = tmp_path / "reports" / "audit.json"
    a_res = runner.invoke(app, ["audit", str(tmp_path), "--json", "--output", str(audit_out)])
    assert a_res.exit_code == 0
    assert json.loads(audit_out.read_text(encoding="utf-8"))["total_reclaimable_bytes"] == 1792

    docker_out = tmp_path / "reports" / "docker.json"
    d_res = runner.invoke(app, ["docker", "scan", "--json", "--output", str(docker_out)])
    assert d_res.exit_code == 0
    assert json.loads(docker_out.read_text(encoding="utf-8"))["count"] == 1

    global_out = tmp_path / "reports" / "global.json"
    g_res = runner.invoke(app, ["global", "scan", "--json", "--output", str(global_out)])
    assert g_res.exit_code == 0
    assert json.loads(global_out.read_text(encoding="utf-8"))["count"] == 1

    bad_res = runner.invoke(app, ["audit", str(tmp_path), "--output", str(audit_out)])
    assert bad_res.exit_code == 1
    assert "--output requires --json" in bad_res.stdout


@pytest.mark.bare_names
def test_config_init_and_show_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify `devsweep config init` creates devsweep.toml and `devsweep config show` reads it."""
    monkeypatch.chdir(tmp_path)

    init_res = runner.invoke(app, ["config", "init", "--no-color"])
    assert init_res.exit_code == 0
    cfg_path = tmp_path / "devsweep.toml"
    assert cfg_path.is_file()

    # Second init without --force fails safely
    dup_res = runner.invoke(app, ["config", "init", "--no-color"])
    assert dup_res.exit_code == 1
    assert "already exists" in dup_res.stdout

    # --force overwrites cleanly
    force_res = runner.invoke(app, ["config", "init", "--force", "--no-color"])
    assert force_res.exit_code == 0

    show_res = runner.invoke(app, ["config", "show", "--no-color"])
    assert show_res.exit_code == 0
    assert "trash:                 False" in show_res.stdout
    assert "older_than:            30d" in show_res.stdout
