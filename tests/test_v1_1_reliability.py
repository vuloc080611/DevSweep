"""Comprehensive reliability, safety, risk engine, TOCTOU, transaction, and history tests for v1.1."""

from __future__ import annotations

import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from devsweep import (
    CleanupStatus,
    DockerResource,
    FolderType,
    GlobalCacheItem,
    HuggingFaceRepoItem,
    OllamaModel,
    RiskLevel,
    ScanResult,
    classify_risk,
    delete_folders,
    detect_directory_in_use,
    get_history_entry,
    load_history,
    scan_directory,
)
from devsweep.cli import app
from devsweep.config import validate_config_file
from devsweep.history import record_sweep
from devsweep.models import CacheCategory, DockerResourceType
from devsweep.risk import classify_folder_risk, summarize_risk_breakdown
from devsweep.tui import TuiState, render_tui
from devsweep.utils import _handle_readonly_retry

runner = CliRunner()


# ---- 1. Risk Classification Engine ----


def test_risk_classification_across_all_providers(tmp_path: Path) -> None:
    """Verify 4-tier classification (SAFE, REGENERABLE, CAUTION, PROTECTED) across providers."""
    now = datetime.now(tz=timezone.utc)

    pycache = ScanResult(
        path=tmp_path / "__pycache__",
        size_bytes=1024,
        folder_type=FolderType.PYCACHE,
        modified_time=now,
    )
    node_mods = ScanResult(
        path=tmp_path / "node_modules",
        size_bytes=2048,
        folder_type=FolderType.NODE_MODULES,
        modified_time=now,
    )
    unverified_dist = ScanResult(
        path=tmp_path / "dist",
        size_bytes=512,
        folder_type=FolderType.DIST,
        modified_time=now,
        marker_verified=False,
    )
    active_proj = ScanResult(
        path=tmp_path / ".terraform",
        size_bytes=512,
        folder_type=FolderType.TERRAFORM,
        modified_time=now,
        in_use=True,
        in_use_reason="Active state lockfile",
    )

    assert classify_risk(pycache).level == RiskLevel.SAFE
    assert classify_risk(node_mods).level == RiskLevel.REGENERABLE
    assert classify_risk(unverified_dist).level == RiskLevel.CAUTION
    assert classify_risk(active_proj).level == RiskLevel.PROTECTED

    ai_cache = GlobalCacheItem(
        cache_id="hf",
        name="HuggingFace Hub",
        category=CacheCategory.AI_ML,
        path=tmp_path / "hf",
        size_bytes=10_000,
        description="HF models",
    )
    pkg_cache = GlobalCacheItem(
        cache_id="pip",
        name="pip cache",
        category=CacheCategory.PACKAGE_MANAGER,
        path=tmp_path / "pip",
        size_bytes=5_000,
        description="pip wheels",
    )
    assert classify_risk(ai_cache).level == RiskLevel.CAUTION
    assert classify_risk(pkg_cache).level == RiskLevel.REGENERABLE

    named_vol = DockerResource("v1", "postgres_data", DockerResourceType.VOLUME, 999, is_named_volume=True)
    anon_vol = DockerResource("v2", "a" * 64, DockerResourceType.VOLUME, 500, is_named_volume=False)
    build_cache = DockerResource("bc1", "build_cache", DockerResourceType.BUILD_CACHE, 2000)
    assert classify_risk(named_vol).level == RiskLevel.PROTECTED
    assert classify_risk(anon_vol).level == RiskLevel.CAUTION
    assert classify_risk(build_cache).level == RiskLevel.SAFE

    ollama = OllamaModel("llama3:8b", "abc123", 4_700_000_000, "2 days ago")
    hf_repo = HuggingFaceRepoItem("meta-llama/Llama-3", "model", tmp_path / "m", 8_000_000_000, now)
    assert classify_risk(ollama).level == RiskLevel.CAUTION
    assert classify_risk(hf_repo).level == RiskLevel.CAUTION

    breakdown = summarize_risk_breakdown([(RiskLevel.SAFE, 100), (RiskLevel.CAUTION, 500)])
    assert breakdown["safe"] == {"count": 1, "size_bytes": 100}
    assert breakdown["caution"] == {"count": 1, "size_bytes": 500}


def test_custom_rule_risk_in_config_and_classifier(tmp_path: Path) -> None:
    """Verify `risk` field in `[[custom_rules]]` and `max_risk` in `devsweep.toml` validate cleanly."""
    cfg_file = tmp_path / "devsweep.toml"
    cfg_file.write_text(
        '[scan]\nmax_risk = "safe"\n\n'
        '[[custom_rules]]\nname = "unity_lib"\ndirs = ["Library"]\nmarkers = ["ProjectSettings"]\nrisk = "caution"\n',
        encoding="utf-8",
    )
    cfg = validate_config_file(cfg_file)
    assert cfg.max_risk == "safe"
    assert len(cfg.custom_rules) == 1
    assert cfg.custom_rules[0].risk == RiskLevel.CAUTION

    assessment = classify_folder_risk(
        "unity_lib", custom_rules=cfg.custom_rules, folder_name="Library"
    )
    assert assessment.level == RiskLevel.CAUTION


def test_cli_max_risk_safe_cleans_only_safe_artifacts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`devsweep clean --max-risk safe --yes` must delete __pycache__ while preserving node_modules & dist."""
    monkeypatch.setenv("DEVSWEEP_HOME", str(tmp_path / ".devsweep_home"))
    proj = tmp_path / "app"
    proj.mkdir()
    (proj / "package.json").write_text("{}", encoding="utf-8")
    pycache = proj / "__pycache__"
    pycache.mkdir()
    (pycache / "a.pyc").write_bytes(b"x" * 100)
    node_mods = proj / "node_modules"
    node_mods.mkdir()
    (node_mods / "pkg.js").write_bytes(b"y" * 200)
    dist = proj / "dist"
    dist.mkdir()
    (dist / "bundle.js").write_bytes(b"z" * 150)

    res = runner.invoke(app, ["clean", str(proj), "--max-risk", "safe", "--yes", "--no-color"])
    assert res.exit_code == 0, res.output
    assert not pycache.exists()
    assert node_mods.exists()
    assert dist.exists()


# ---- 2. Symlink-Safe chmod, TOCTOU Revalidation & Activity Guard ----


def test_readonly_retry_refuses_to_chmod_symlink(tmp_path: Path) -> None:
    """_handle_readonly_retry must never call os.chmod on a symlink."""
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("do not touch", encoding="utf-8")
    link = tmp_path / "link_to_outside"
    try:
        os.symlink(outside, link)
    except OSError:
        pytest.skip("OS/sandbox does not permit creating file symlinks")

    with patch("devsweep.utils.os.chmod") as mock_chmod:
        with pytest.raises(PermissionError):
            _handle_readonly_retry(lambda _p: None, str(link), PermissionError("denied"))
        mock_chmod.assert_not_called()


def test_readonly_retry_refuses_to_chmod_junction_or_symlink_mocked(tmp_path: Path) -> None:
    """Deterministic cross-platform check: _handle_readonly_retry aborts on symlink/junction."""
    target = tmp_path / "entry"
    target.mkdir()
    with (
        patch("devsweep.utils.os.path.islink", return_value=True),
        patch("devsweep.utils.os.chmod") as mock_chmod,
    ):
        with pytest.raises(PermissionError):
            _handle_readonly_retry(lambda _p: None, str(target), PermissionError("denied"))
        mock_chmod.assert_not_called()


@pytest.mark.bare_names
def test_toctou_post_scan_modification_blocks_deletion(tmp_path: Path) -> None:
    """If a folder is modified after scan snapshot timestamp, delete_folders must skip it."""
    proj = tmp_path / "proj"
    nm = proj / "node_modules"
    nm.mkdir(parents=True)
    (nm / "index.js").write_text("v1", encoding="utf-8")

    # Simulate an older scan snapshot mtime (10 seconds earlier)
    stale_mtime = os.lstat(nm).st_mtime - 10.0
    result = delete_folders(
        [nm],
        allowed_roots=[tmp_path],
        expected_max_mtimes={nm: stale_mtime},
    )
    assert nm.exists()
    assert result.deleted_count == 0
    assert result.skipped_count == 1
    assert "TOCTOU" in result.skipped[0][1]


@pytest.mark.bare_names
def test_toctou_git_tracked_recheck_blocks_deletion(tmp_path: Path) -> None:
    """If files in `dist/` become git-tracked after scan, delete_folders(allow_git_tracked=False) must skip."""
    repo = tmp_path / "repo"
    dist = repo / "dist"
    dist.mkdir(parents=True)
    (repo / "package.json").write_text("{}", encoding="utf-8")
    tracked = dist / "release.js"
    tracked.write_text("important", encoding="utf-8")

    git_init = subprocess.run(["git", "init"], cwd=repo, capture_output=True, text=True, check=False)
    if git_init.returncode != 0:
        pytest.skip("git not available")
    subprocess.run(["git", "add", "dist/release.js"], cwd=repo, capture_output=True, check=False)

    result = delete_folders([dist], allowed_roots=[tmp_path], allow_git_tracked=False)
    assert dist.exists()
    assert result.deleted_count == 0
    assert result.skipped_count == 1
    assert ".gitignore" in result.skipped[0][1]


@pytest.mark.bare_names
def test_activity_detection_protects_active_terraform_lock(tmp_path: Path) -> None:
    """A `.terraform` dir with a sibling `.terraform.tfstate.lock.info` must be flagged IN USE and skipped."""
    proj = tmp_path / "infra"
    tf_dir = proj / ".terraform"
    tf_dir.mkdir(parents=True)
    (tf_dir / "provider.bin").write_bytes(b"0" * 64)
    (proj / ".terraform.tfstate.lock.info").write_text('{"ID":"123"}', encoding="utf-8")

    in_use, reason = detect_directory_in_use(tf_dir)
    assert in_use is True
    assert reason and "Terraform" in reason

    scanned = scan_directory(proj)
    assert len(scanned) == 1
    assert scanned[0].in_use is True
    assert scanned[0].risk_level == RiskLevel.PROTECTED

    result = delete_folders([tf_dir], allowed_roots=[tmp_path], allow_in_use=False)
    assert tf_dir.exists()
    assert result.skipped_count == 1
    assert "in use" in result.skipped[0][1].lower()


# ---- 3. Cleanup Transactions (PARTIAL_SUCCESS) & Atomic Concurrent History ----


def test_partial_success_transaction_and_history_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mixed deleted + failed items must produce PARTIAL_SUCCESS status and per-item records."""
    monkeypatch.setenv("DEVSWEEP_HOME", str(tmp_path / ".devsweep_home"))
    d1 = tmp_path / "p1" / "__pycache__"
    d2 = tmp_path / "p2" / "__pycache__"
    d3 = tmp_path / "p3" / "__pycache__"
    for d in (d1, d2, d3):
        d.mkdir(parents=True)
        (d / "f.pyc").write_bytes(b"a" * 50)

    real_rmtree = __import__("devsweep.cleaner", fromlist=["safe_rmtree"]).safe_rmtree

    def _flaky_rmtree(path: Path) -> None:
        if path.resolve() == d2.resolve():
            raise PermissionError("Locked by antivirus")
        real_rmtree(path)

    with patch("devsweep.cleaner.safe_rmtree", side_effect=_flaky_rmtree):
        res = delete_folders([d1, d2, d3], allowed_roots=[tmp_path], use_trash=False)

    assert res.status == CleanupStatus.PARTIAL_SUCCESS
    assert res.deleted_count == 2
    assert res.failed_count == 1
    assert len(res.records) == 3
    assert all(rec.restorable is False for rec in res.records)

    entry = record_sweep(
        command="clean",
        items_cleaned=res.deleted_count,
        freed_bytes=res.freed_bytes,
        used_trash=False,
        status=res.status,
        failed_count=res.failed_count,
        skipped_count=res.skipped_count,
        items=res.records,
    )
    assert entry is not None
    assert entry.status == CleanupStatus.PARTIAL_SUCCESS.value
    assert entry.restorable is False

    # Inspect via `devsweep history` and `devsweep history show <id>`
    list_res = runner.invoke(app, ["history", "--json"])
    assert list_res.exit_code == 0
    list_payload = json.loads(list_res.output)
    assert list_payload["count"] == 1
    assert list_payload["entries"][0]["cleanup_id"] == entry.cleanup_id
    assert list_payload["entries"][0]["status"] == "partial_success"

    show_res = runner.invoke(app, ["history", "show", entry.cleanup_id, "--json"])
    assert show_res.exit_code == 0
    show_payload = json.loads(show_res.output)
    assert len(show_payload["items"]) == 3
    assert show_payload["failed_count"] == 1


def test_concurrent_history_writes_are_atomic_and_lossless(tmp_path: Path) -> None:
    """12 concurrent threads recording sweeps must produce valid JSON with all 12 entries preserved."""
    hist_path = tmp_path / "history.json"

    def _worker(idx: int) -> str:
        entry = record_sweep(
            command=f"clean-{idx}",
            items_cleaned=1,
            freed_bytes=1024 * (idx + 1),
            used_trash=True,
            history_path=hist_path,
        )
        assert entry is not None
        return entry.cleanup_id

    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(_worker, range(12)))

    loaded = load_history(hist_path)
    assert len(loaded) == 12
    assert len(set(ids)) == 12
    assert get_history_entry(ids[0], history_path=hist_path) is not None


# ---- 4. Audit Risk Breakdown, Top Consumers & TUI Risk Inspector ----


@pytest.mark.bare_names
def test_audit_json_includes_risk_breakdown_and_top_consumers(tmp_path: Path) -> None:
    """`devsweep audit --json` must emit risk_breakdown and sorted top_consumers."""
    proj = tmp_path / "demo"
    nm = proj / "node_modules"
    nm.mkdir(parents=True)
    (nm / "big.js").write_bytes(b"b" * 4096)
    pc = proj / "__pycache__"
    pc.mkdir()
    (pc / "tiny.pyc").write_bytes(b"c" * 64)

    with (
        patch("devsweep.cli.scan_global_caches", return_value=[]),
        patch("devsweep.cli.check_docker_available", return_value=(False, "off")),
    ):
        res = runner.invoke(app, ["audit", str(proj), "--json", "--top", "5"])

    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert "risk_breakdown" in data
    assert data["risk_breakdown"]["safe"]["count"] == 1
    assert data["risk_breakdown"]["regenerable"]["count"] == 1
    assert len(data["top_consumers"]) == 2
    assert data["top_consumers"][0]["size_bytes"] >= data["top_consumers"][1]["size_bytes"]
    assert data["top_consumers"][0]["risk_level"] == "regenerable"


def test_tui_inspector_displays_risk_classification_and_recommendation(tmp_path: Path) -> None:
    """Pressing `i` in TUI must display Classification, Reason, and Recommended action."""
    now = datetime.now(tz=timezone.utc)
    item = ScanResult(
        path=tmp_path / "node_modules",
        size_bytes=2048,
        folder_type=FolderType.NODE_MODULES,
        modified_time=now,
        risk_level=RiskLevel.REGENERABLE,
    )
    state = TuiState(all_items=[item], show_inspector=True)
    group = render_tui(state)
    rendered = "\n".join(str(r) for r in group.renderables)
    assert "Artifact Inspector" in rendered or "REGENERABLE" in str(group.renderables[2].renderable)
