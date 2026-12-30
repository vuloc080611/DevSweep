"""Comprehensive tests for DevSweep v0.4.0 safety, AI/global caches, audit, config, stats, and OS edge cases."""

import json
import os
import shutil
import stat
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

from devsweep.caches import (
    clean_global_caches,
    parse_cache_categories,
    scan_global_caches,
)
from devsweep.cleaner import delete_folders, validate_deletion_target
from devsweep.cli import app
from devsweep.config import load_config
from devsweep.display import show_audit_dashboard, show_delete_summary
from devsweep.docker import (
    is_anonymous_volume,
    parse_docker_types,
    scan_docker_resources_detailed,
)
from devsweep.models import (
    CacheCategory,
    DeleteResult,
    DockerResource,
    DockerResourceType,
    FolderType,
    GlobalCacheItem,
    ScanResult,
)
from devsweep.scanner import (
    calculate_dir_size,
    classify_folder,
    filter_by_min_age,
    scan_directory,
)
from devsweep.stats import load_history, record_sweep, reset_history, summarize_history
from devsweep.utils import (
    format_age,
    is_path_junction,
    parse_duration,
    safe_rmtree,
    to_extended_path,
)

runner = CliRunner()


# ---- 1. Duration & Age helpers ----


def test_parse_duration_and_format_age() -> None:
    """Verify duration parsing and age formatting across all supported units."""
    assert parse_duration("12h") == timedelta(hours=12)
    assert parse_duration("30d") == timedelta(days=30)
    assert parse_duration("2w") == timedelta(days=14)
    assert parse_duration("3m") == timedelta(days=90)
    assert parse_duration("1y") == timedelta(days=365)

    with pytest.raises(ValueError, match="Invalid duration"):
        parse_duration("abc")
    with pytest.raises(ValueError, match="Unknown duration unit"):
        parse_duration("5x")

    now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
    assert format_age(now - timedelta(minutes=10), now=now) == "today"
    assert format_age(now - timedelta(hours=5), now=now) == "5h ago"
    assert format_age(now - timedelta(days=4), now=now) == "4d ago"
    assert format_age(now - timedelta(days=21), now=now) == "3w ago"
    assert format_age(now - timedelta(days=95), now=now) == "3mo ago"
    assert format_age(now - timedelta(days=400), now=now) == "1y ago"


# ---- 2. Docker Named-Volume Protection & --type Filter ----


def test_docker_named_volume_protection_and_type_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify named volumes (databases) are excluded by default and opt-in via flag."""
    assert is_anonymous_volume("a" * 64, "com.docker.volume.anonymous=") is True
    assert is_anonymous_volume("a" * 64, "") is True
    assert is_anonymous_volume("postgres_data", "") is False
    assert is_anonymous_volume("a" * 64, "com.docker.compose.volume=db") is False

    assert parse_docker_types(["image,build-cache"]) == {
        DockerResourceType.IMAGE,
        DockerResourceType.BUILD_CACHE,
    }
    with pytest.raises(ValueError, match="Unknown Docker resource type"):
        parse_docker_types(["network"])

    def fake_run(cmd: list[str], *args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[1] == "volume":
            lines = "\n".join(
                [
                    json.dumps(
                        {
                            "Name": "b" * 64,
                            "Driver": "local",
                            "Labels": "com.docker.volume.anonymous=",
                        }
                    ),
                    json.dumps(
                        {
                            "Name": "app_postgres_data",
                            "Driver": "local",
                            "Labels": "com.docker.compose.project=app",
                        }
                    ),
                ]
            )
            return subprocess.CompletedProcess(cmd, 0, stdout=lines + "\n", stderr="")
        if cmd[1:3] == ["system", "df"] and "-v" in cmd:
            payload = json.dumps(
                {
                    "Volumes": [
                        {"Name": "b" * 64, "Size": "20MB"},
                        {"Name": "app_postgres_data", "Size": "2GB"},
                    ]
                }
            )
            return subprocess.CompletedProcess(cmd, 0, stdout=payload + "\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    safe_res, protected = scan_docker_resources_detailed(
        include_named_volumes=False, resource_types={DockerResourceType.VOLUME}
    )
    assert [r.name for r in safe_res] == ["b" * 64]
    assert protected == ["app_postgres_data"]

    all_res, protected_all = scan_docker_resources_detailed(
        include_named_volumes=True, resource_types={DockerResourceType.VOLUME}
    )
    assert len(all_res) == 2
    assert protected_all == []
    named_item = next(r for r in all_res if r.name == "app_postgres_data")
    assert named_item.is_named_volume is True
    assert "NAMED - DATA RISK" in named_item.status


# ---- 3. Trash / Recycle Bin Support ----


@pytest.mark.bare_names
def test_delete_folders_trash_mode_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify `--trash` delegates to move_to_trash and updates summary output."""
    nm = tmp_path / "web" / "node_modules"
    nm.mkdir(parents=True)
    (nm / "pkg.js").write_bytes(b"x" * 1024)

    trashed_targets: list[Path] = []

    def fake_move_to_trash(target: Path) -> None:
        trashed_targets.append(target)
        shutil.rmtree(target)

    monkeypatch.setattr("devsweep.cleaner.move_to_trash", fake_move_to_trash)
    monkeypatch.setenv("DEVSWEEP_HOME", str(tmp_path / ".devsweep_home"))

    result = delete_folders([nm], allowed_roots=[tmp_path], use_trash=True)
    assert result.used_trash is True
    assert result.deleted_count == 1
    assert result.freed_bytes == 1024
    assert trashed_targets == [nm.resolve()]

    buf = StringIO()
    show_delete_summary(result, console=Console(file=buf, no_color=True, width=100))
    assert "Moved to Trash: 1 folder(s)" in buf.getvalue()

    nm2 = tmp_path / "api" / ".venv"
    nm2.mkdir(parents=True)
    (nm2 / "pyvenv.cfg").write_bytes(b"v" * 2048)

    cli_res = runner.invoke(app, ["clean", str(tmp_path), "--trash", "--yes", "--no-color"])
    assert cli_res.exit_code == 0
    assert "Moved to Trash: 1 folder(s)" in cli_res.stdout
    assert not nm2.exists()


# ---- 4. Windows & Filesystem Edge Cases (Read-Only, Junctions, Hardlinks, Long Paths) ----


def test_safe_rmtree_deletes_readonly_files(tmp_path: Path) -> None:
    """Verify safe_rmtree handles read-only files (WinError 5 / EACCES) cleanly."""
    nm = tmp_path / "proj" / "node_modules"
    nm.mkdir(parents=True)
    ro_file = nm / "readonly.bin"
    ro_file.write_bytes(b"r" * 512)
    os.chmod(ro_file, stat.S_IREAD)

    safe_rmtree(nm)
    assert not nm.exists()


def test_hardlink_deduplication_in_dir_size(tmp_path: Path) -> None:
    """Verify hardlinked files (e.g. pnpm/uv) are counted once instead of double-counted."""
    nm = tmp_path / "node_modules"
    nm.mkdir()
    f1 = nm / "a.bin"
    f2 = nm / "b.bin"
    f1.write_bytes(b"h" * 4096)
    try:
        os.link(f1, f2)
    except OSError:
        pytest.skip("Filesystem does not support hardlinks")

    assert calculate_dir_size(nm) == 4096


def test_to_extended_path_windows_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify extended-length prefixing for long paths and UNC paths on Windows."""
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(sys, "platform", "win32")

    short_path = "C:\\work\\app"
    assert to_extended_path(short_path) == short_path
    assert to_extended_path(short_path, force=True).startswith("\\\\?\\")
    already = "\\\\?\\C:\\work\\app"
    assert to_extended_path(already, force=True) == already


@pytest.mark.skipif(sys.platform != "win32", reason="NTFS junction test runs on Windows")
def test_real_windows_ntfs_junction_is_never_scanned_or_deleted(tmp_path: Path) -> None:
    """Verify real Windows NTFS junctions are detected and protected end-to-end."""
    import _winapi

    secret_target = tmp_path / "important_source"
    secret_target.mkdir()
    secret_file = secret_target / "keep.txt"
    secret_file.write_text("do not delete", encoding="utf-8")

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    junction_nm = workspace / "node_modules"
    try:
        _winapi.CreateJunction(str(secret_target), str(junction_nm))
    except OSError:
        pytest.skip("Filesystem/sandbox does not permit creating NTFS junctions")

    try:
        assert is_path_junction(junction_nm) is True
        # Also verify Python 3.10/3.11 lstat fallback when os.path.isjunction is absent.
        assert scan_directory(workspace) == []

        ok, reason = validate_deletion_target(junction_nm, allowed_roots=[workspace])
        assert ok is False
        assert reason is not None
        assert "junction" in reason.lower()
        assert secret_file.exists()
    finally:
        os.rmdir(junction_nm)


def test_is_path_junction_python310_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify Python 3.10/3.11 lstat reparse-tag fallback detects NTFS mount points."""
    target = tmp_path / "fake_junction"
    target.mkdir()

    class _FakeStat:
        st_reparse_tag = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
        st_file_attributes = 0x0400

    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os.path, "isjunction", None, raising=False)
    monkeypatch.setattr(os, "lstat", lambda _p: _FakeStat())

    assert is_path_junction(target) is True


# ---- 5. Project Markers, Modern Stacks & Git-Tracked Guard ----


def test_modern_stacks_and_marker_required_folders(tmp_path: Path) -> None:
    """Verify new stacks (.svelte-kit, .terraform, .NET bin/obj, Next out) and strict markers."""
    for name, expected in [
        (".svelte-kit", FolderType.SVELTE_KIT),
        (".astro", FolderType.ASTRO),
        (".angular", FolderType.ANGULAR),
        (".dart_tool", FolderType.DART_TOOL),
        (".terraform", FolderType.TERRAFORM),
        (".tox", FolderType.TOX),
    ]:
        d = tmp_path / "modern" / name
        d.mkdir(parents=True)
        assert classify_folder(d) is None
        assert classify_folder(d, strict_markers=False) == expected

    # .NET bin/obj require sibling *.csproj
    plain_bin = tmp_path / "plain_app" / "bin"
    plain_bin.mkdir(parents=True)
    assert classify_folder(plain_bin) is None

    dotnet_app = tmp_path / "dotnet_app"
    (dotnet_app / "bin").mkdir(parents=True)
    (dotnet_app / "obj").mkdir(parents=True)
    (dotnet_app / "App.csproj").write_text("<Project />", encoding="utf-8")
    assert classify_folder(dotnet_app / "bin") == FolderType.DOTNET_BIN
    assert classify_folder(dotnet_app / "obj") == FolderType.DOTNET_OBJ

    # Strict markers guard `build` without manifest
    stray_build = tmp_path / "stray" / "build"
    stray_build.mkdir(parents=True)
    assert classify_folder(stray_build, strict_markers=True) is None
    (tmp_path / "stray" / "package.json").write_text("{}", encoding="utf-8")
    assert classify_folder(stray_build, strict_markers=True) == FolderType.BUILD


@pytest.mark.skipif(shutil.which("git") is None, reason="git CLI not installed")
@pytest.mark.bare_names
def test_git_tracked_build_folder_is_automatically_protected(tmp_path: Path) -> None:
    """Verify a git-tracked `build/` source folder is skipped while untracked `node_modules/` is found."""
    repo = tmp_path / "repo"
    tracked_build = repo / "build" / "scripts"
    untracked_nm = repo / "node_modules"
    tracked_build.mkdir(parents=True)
    untracked_nm.mkdir(parents=True)
    (tracked_build / "orchestrate.ts").write_text("export const ok = true;\n", encoding="utf-8")
    (untracked_nm / "lib.js").write_bytes(b"n" * 256)

    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "add", "build/scripts/orchestrate.ts"], cwd=repo, check=True, capture_output=True)

    skipped_tracked: list[Path] = []
    safe_results = scan_directory(repo, skipped_tracked=skipped_tracked)
    assert [r.path for r in safe_results] == [untracked_nm]
    assert repo / "build" in skipped_tracked

    override_results = scan_directory(repo, skip_git_tracked=False)
    assert {r.path for r in override_results} == {untracked_nm, repo / "build"}


# ---- 6. Project Age Filtering, Sorting, and --top ----


@pytest.mark.bare_names
def test_older_than_sort_and_top_cli(tmp_path: Path) -> None:
    """Verify `--older-than`, `--sort age`, and `--top` work end-to-end."""
    old_proj = tmp_path / "old_app"
    new_proj = tmp_path / "new_app"
    old_nm = old_proj / "node_modules"
    new_nm = new_proj / "node_modules"
    old_nm.mkdir(parents=True)
    new_nm.mkdir(parents=True)
    (old_nm / "a.js").write_bytes(b"a" * 500)
    (new_nm / "b.js").write_bytes(b"b" * 2000)

    old_ts = (datetime.now(tz=timezone.utc) - timedelta(days=90)).timestamp()
    os.utime(old_nm, (old_ts, old_ts))
    os.utime(old_proj, (old_ts, old_ts))

    res = runner.invoke(
        app,
        ["scan", str(tmp_path), "--older-than", "30d", "--sort", "age", "--top", "1", "--json"],
    )
    assert res.exit_code == 0
    payload = json.loads(res.stdout)
    assert payload["count"] == 1
    assert Path(payload["items"][0]["path"]) == old_nm

    now = datetime.now(tz=timezone.utc)
    r_old = ScanResult(old_nm, 500, FolderType.NODE_MODULES, now - timedelta(days=60))
    r_new = ScanResult(new_nm, 2000, FolderType.NODE_MODULES, now - timedelta(days=2))
    assert filter_by_min_age([r_old, r_new], timedelta(days=30), now=now) == [r_old]


# ---- 7. Global & AI/ML Caches + Unified Audit Dashboard ----


def test_global_caches_scan_and_safe_clean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify discovery of AI/ML & package caches and protection of Ollama blobs."""
    fake_home = tmp_path / "home"
    hf = fake_home / ".cache" / "huggingface" / "hub"
    ollama = fake_home / ".ollama" / "models"
    cargo = fake_home / ".cargo" / "registry" / "cache"
    hf.mkdir(parents=True)
    ollama.mkdir(parents=True)
    cargo.mkdir(parents=True)
    (hf / "model.bin").write_bytes(b"m" * 4096)
    (ollama / "blob").write_bytes(b"o" * 8192)
    (cargo / "crate.tar").write_bytes(b"c" * 2048)

    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    monkeypatch.delenv("OLLAMA_MODELS", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(fake_home / ".cache"))
    monkeypatch.setenv("XDG_DATA_HOME", str(fake_home / ".local" / "share"))
    monkeypatch.setenv("LOCALAPPDATA", str(fake_home / "AppData" / "Local"))

    assert parse_cache_categories(["ai,packages"]) == {
        CacheCategory.AI_ML,
        CacheCategory.PACKAGE_MANAGER,
    }
    with pytest.raises(ValueError, match="Unknown cache category"):
        parse_cache_categories(["unknown"])

    found = scan_global_caches(home_dir=fake_home, platform="linux")
    by_id = {c.cache_id: c for c in found}
    assert {"huggingface", "ollama", "cargo"}.issubset(by_id.keys())
    assert by_id["ollama"].safe_direct_delete is False

    # Cleaning Ollama must skip (never manually wipe model blobs), while cargo cleans cleanly.
    clean_res = clean_global_caches([by_id["ollama"], by_id["cargo"]], dry_run=False)
    assert clean_res.cleaned_count == 1
    assert clean_res.skipped_count == 1
    assert ollama.exists()
    assert not cargo.exists()


@pytest.mark.bare_names
def test_audit_dashboard_and_cli_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify unified `devsweep audit` works in both Rich and JSON modes."""
    nm = tmp_path / "web" / "node_modules"
    nm.mkdir(parents=True)
    (nm / "index.js").write_bytes(b"x" * 1024)

    fake_cache = GlobalCacheItem(
        cache_id="huggingface",
        name="HuggingFace Hub Cache",
        category=CacheCategory.AI_ML,
        path=tmp_path / "hf",
        size_bytes=5000,
        description="Models",
    )
    fake_docker = DockerResource("img1", "dangling", DockerResourceType.IMAGE, 3000)

    monkeypatch.setattr("devsweep.cli.scan_global_caches", lambda **_: [fake_cache])
    monkeypatch.setattr("devsweep.cli.check_docker_available", lambda: (True, None))
    monkeypatch.setattr("devsweep.cli.scan_docker_resources", lambda: [fake_docker])

    json_res = runner.invoke(app, ["audit", str(tmp_path), "--json"])
    assert json_res.exit_code == 0
    payload = json.loads(json_res.stdout)
    assert payload["total_reclaimable_bytes"] == 9024
    assert payload["categories"]["projects"]["count"] == 1
    assert payload["categories"]["global_caches"]["bytes"] == 5000
    assert payload["categories"]["docker"]["bytes"] == 3000

    buf = StringIO()
    show_audit_dashboard(
        project_items=[ScanResult(nm, 1024, FolderType.NODE_MODULES, datetime.now(tz=timezone.utc))],
        global_items=[fake_cache],
        docker_items=[fake_docker],
        docker_available=True,
        disk_free_bytes=10 * 1024**3,
        disk_total_bytes=100 * 1024**3,
        console=Console(file=buf, no_color=True, width=120),
    )
    out = buf.getvalue()
    assert "DevSweep Disk Audit X-Ray" in out
    assert "AI / ML Caches" in out
    assert "after sweep" in out


# ---- 8. Config (`devsweep.toml`) & Lifetime Stats (`devsweep stats`) ----


def test_devsweep_toml_config_and_stats_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify `devsweep.toml` loading and `devsweep stats` persistence/reset."""
    cfg_file = tmp_path / "devsweep.toml"
    cfg_file.write_text(
        '[clean]\ntrash = true\n\n[scan]\nolder_than = "14d"\nsort = "age"\nexclude = ["vendor"]\n',
        encoding="utf-8",
    )
    cfg = load_config(cwd=tmp_path)
    assert cfg.trash is True
    assert cfg.older_than == "14d"
    assert cfg.sort == "age"
    assert cfg.exclude == ["vendor"]

    hist_dir = tmp_path / ".devsweep_stats"
    monkeypatch.setenv("DEVSWEEP_HOME", str(hist_dir))
    assert load_history() == []

    record_sweep(command="clean", items_cleaned=3, freed_bytes=2048, used_trash=True)
    record_sweep(command="docker", items_cleaned=2, freed_bytes=4096, used_trash=False)

    summary = summarize_history(load_history())
    assert summary["total_sweeps"] == 2
    assert summary["total_freed_bytes"] == 6144
    assert summary["biggest_sweep_bytes"] == 4096

    stats_res = runner.invoke(app, ["stats", "--json"])
    assert stats_res.exit_code == 0
    stats_payload = json.loads(stats_res.stdout)
    assert stats_payload["total_freed_bytes"] == 6144

    reset_res = runner.invoke(app, ["stats", "--reset", "--no-color"])
    assert reset_res.exit_code == 0
    assert "Cleanup history cleared." in reset_res.stdout
    assert reset_history() is False
    assert load_history() == []


def test_show_delete_summary_tracks_trash_and_permanent() -> None:
    """Verify DeleteResult displays accurate wording for Trash vs permanent delete."""
    buf = StringIO()
    res = DeleteResult(deleted=[Path("a/node_modules")], freed_bytes=1024, used_trash=False)
    show_delete_summary(res, console=Console(file=buf, no_color=True, width=100))
    assert "Deleted: 1 folder(s)" in buf.getvalue()


def test_global_cli_and_docker_type_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify `devsweep global scan --json` and `devsweep docker scan --type` CLI flows."""
    fake_cache = GlobalCacheItem(
        cache_id="uv",
        name="uv Cache",
        category=CacheCategory.PACKAGE_MANAGER,
        path=tmp_path / "uv_cache",
        size_bytes=4096,
        description="Global uv cache",
    )
    monkeypatch.setattr("devsweep.cli.scan_global_caches", lambda **_: [fake_cache])
    g_res = runner.invoke(app, ["global", "scan", "--category", "packages", "--json"])
    assert g_res.exit_code == 0
    g_payload = json.loads(g_res.stdout)
    assert g_payload["count"] == 1
    assert g_payload["caches"][0]["cache_id"] == "uv"

    img = DockerResource("sha256:1", "dangling", DockerResourceType.IMAGE, 1024)
    monkeypatch.setattr("devsweep.cli.check_docker_available", lambda: (True, None))
    monkeypatch.setattr(
        "devsweep.cli.scan_docker_resources_detailed",
        lambda **_: ([img], ["postgres_data"]),
    )
    d_res = runner.invoke(app, ["docker", "scan", "--type", "image", "--json"])
    assert d_res.exit_code == 0
    d_payload = json.loads(d_res.stdout)
    assert d_payload["count"] == 1
    assert d_payload["protected_named_volumes"] == ["postgres_data"]

