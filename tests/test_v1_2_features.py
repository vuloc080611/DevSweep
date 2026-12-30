"""Unit, CLI, and schema tests for audit comparison, rule-based recommendations, and Disk Health Overview."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from devsweep import (
    DockerResource,
    FolderType,
    GlobalCacheItem,
    RiskLevel,
    ScanResult,
    build_audit_snapshot,
    build_cleanup_recommendations,
    compare_audit_snapshots,
    load_audit_snapshots,
    record_audit_snapshot,
)
from devsweep.audit_history import format_signed_delta
from devsweep.cli import app
from devsweep.models import CacheCategory, DockerResourceType

runner = CliRunner()


def test_audit_snapshot_persistence_and_comparison(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Audit snapshots persist atomically under DEVSWEEP_HOME and compute accurate deltas."""
    monkeypatch.setenv("DEVSWEEP_HOME", str(tmp_path / ".devsweep_home"))
    now = datetime.now(timezone.utc)

    snap1 = build_audit_snapshot(
        roots=[tmp_path],
        project_items=[
            ScanResult(
                path=tmp_path / "app" / "node_modules",
                size_bytes=1_000_000,
                folder_type=FolderType.NODE_MODULES,
                modified_time=now,
            )
        ],
        global_items=[
            GlobalCacheItem(
                cache_id="hf",
                name="HuggingFace Hub",
                category=CacheCategory.AI_ML,
                path=tmp_path / "hf",
                size_bytes=5_000_000,
                description="AI models",
            )
        ],
        docker_items=[],
        disk_free_bytes=100_000_000,
        disk_total_bytes=500_000_000,
        timestamp="2026-12-18T10:00:00+00:00",
    )
    record_audit_snapshot(snap1)

    snap2 = build_audit_snapshot(
        roots=[tmp_path],
        project_items=[
            ScanResult(
                path=tmp_path / "app" / "node_modules",
                size_bytes=3_500_000,
                folder_type=FolderType.NODE_MODULES,
                modified_time=now,
            ),
            ScanResult(
                path=tmp_path / "py" / "__pycache__",
                size_bytes=200_000,
                folder_type=FolderType.PYCACHE,
                modified_time=now,
            ),
        ],
        global_items=[
            GlobalCacheItem(
                cache_id="hf",
                name="HuggingFace Hub",
                category=CacheCategory.AI_ML,
                path=tmp_path / "hf",
                size_bytes=5_000_000,
                description="AI models",
            )
        ],
        docker_items=[],
        disk_free_bytes=97_300_000,
        disk_total_bytes=500_000_000,
        timestamp="2026-12-19T10:00:00+00:00",
    )
    record_audit_snapshot(snap2)

    loaded = load_audit_snapshots()
    assert len(loaded) == 2

    comp = compare_audit_snapshots(loaded[0], loaded[1])
    assert comp.total_previous_bytes == 6_000_000
    assert comp.total_current_bytes == 8_700_000
    assert comp.total_delta_bytes == 2_700_000
    assert comp.fastest_growing == "Node.js / Frontend"
    assert format_signed_delta(0) == "No change"
    assert format_signed_delta(1024).startswith("+")
    assert format_signed_delta(-1024).startswith("-")


@pytest.mark.bare_names
def test_cli_audit_compare_and_disk_health_overview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`devsweep audit --compare` compares against previous snapshot and emits Disk Health Overview."""
    monkeypatch.setenv("DEVSWEEP_HOME", str(tmp_path / ".devsweep_home"))
    proj = tmp_path / "ws"
    nm = proj / "node_modules"
    nm.mkdir(parents=True)
    (nm / "a.js").write_bytes(b"a" * 4096)

    with (
        patch("devsweep.cli.scan_global_caches", return_value=[]),
        patch("devsweep.cli.check_docker_available", return_value=(False, "offline")),
        patch("devsweep.cli.scan_docker_resources", return_value=[]),
    ):
        # Run 1: baseline saved
        res1 = runner.invoke(app, ["audit", str(proj), "--json"])
        assert res1.exit_code == 0, res1.output
        data1 = json.loads(res1.output)
        assert data1["disk_total_bytes"] is not None
        assert data1["disk_used_bytes"] is not None
        assert data1["estimated_free_bytes"] is not None
        assert data1["protected_bytes"] == 0
        assert "recommendations" in data1

        # Add more bytes so run 2 detects growth
        (nm / "b.js").write_bytes(b"b" * 8192)
        res2 = runner.invoke(app, ["audit", str(proj), "--compare", "--json"])
        assert res2.exit_code == 0, res2.output
        data2 = json.loads(res2.output)
        assert "comparison" in data2
        assert data2["comparison"]["total_delta_bytes"] == 8192
        assert data2["comparison"]["fastest_growing"] == "Node.js / Frontend"

        # Table mode with --compare --no-save renders Disk Health Overview & Comparison
        res3 = runner.invoke(app, ["audit", str(proj), "--compare", "--no-save", "--no-color"])
        assert res3.exit_code == 0, res3.output
        assert "Disk Health Overview" in res3.output
        assert "Disk Usage Comparison" in res3.output
        assert len(load_audit_snapshots()) == 2


def test_rule_based_cleanup_recommendations_prioritization(tmp_path: Path) -> None:
    """Recommendations prioritize SAFE & stale REGENERABLE ('Clean') ahead of CAUTION AI models."""
    now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    stale_dt = now - timedelta(days=45)
    fresh_dt = now - timedelta(days=2)

    project_items = [
        ScanResult(
            path=tmp_path / "p1" / "__pycache__",
            size_bytes=50_000,
            folder_type=FolderType.PYCACHE,
            modified_time=fresh_dt,
            risk_level=RiskLevel.SAFE,
        ),
        ScanResult(
            path=tmp_path / "old_app" / "node_modules",
            size_bytes=2_000_000,
            folder_type=FolderType.NODE_MODULES,
            modified_time=stale_dt,
            risk_level=RiskLevel.REGENERABLE,
        ),
        ScanResult(
            path=tmp_path / "active_app" / ".venv",
            size_bytes=1_000_000,
            folder_type=FolderType.VENV,
            modified_time=fresh_dt,
            risk_level=RiskLevel.REGENERABLE,
        ),
    ]
    global_items = [
        GlobalCacheItem(
            cache_id="ollama",
            name="Ollama Models",
            category=CacheCategory.AI_ML,
            path=tmp_path / "ollama",
            size_bytes=10_000_000,
            description="Local LLM models",
        )
    ]
    docker_items = [
        DockerResource(
            resource_id="buildcache",
            name="Docker Build Cache",
            resource_type=DockerResourceType.BUILD_CACHE,
            size_bytes=500_000,
        )
    ]

    summary = build_cleanup_recommendations(
        project_items=project_items,
        global_items=global_items,
        docker_items=docker_items,
        stale_days=30,
        now=now,
    )
    assert len(summary.recommendations) == 5
    # First 3 are immediate "Clean" actions (stale deps 2M, docker build cache 500K, safe caches 50K)
    clean_recs = [r for r in summary.recommendations if r.recommendation == "Clean"]
    assert len(clean_recs) == 3
    assert summary.recommended_recovery_bytes == 2_550_000
    assert summary.total_analyzed_bytes == 13_550_000

    # AI models must be marked "Keep unused only" and appear after "Clean" / "Review"
    ai_rec = next(r for r in summary.recommendations if r.category == "ai_ml")
    assert ai_rec.recommendation == "Keep unused only"
    assert ai_rec.risk_level == RiskLevel.CAUTION
    assert ai_rec.rank == len(summary.recommendations)


def test_cli_recommend_json_and_table(tmp_path: Path) -> None:
    """`devsweep recommend` renders both JSON and Rich table outputs cleanly."""
    proj = tmp_path / "proj"
    cache = proj / "__pycache__"
    cache.mkdir(parents=True)
    (cache / "m.pyc").write_bytes(b"x" * 2048)

    with (
        patch("devsweep.cli.scan_global_caches", return_value=[]),
        patch("devsweep.cli.check_docker_available", return_value=(False, "offline")),
        patch("devsweep.cli.scan_docker_resources", return_value=[]),
    ):
        res_json = runner.invoke(app, ["recommend", str(proj), "--json"])
        assert res_json.exit_code == 0, res_json.output
        data = json.loads(res_json.output)
        assert data["recommended_recovery_bytes"] == 2048
        assert len(data["items"]) == 1
        assert data["items"][0]["recommendation"] == "Clean"

        res_table = runner.invoke(app, ["recommend", str(proj), "--no-color"])
        assert res_table.exit_code == 0, res_table.output
        assert "DevSweep Cleanup Recommendations" in res_table.output
        assert "Recommended immediate recovery" in res_table.output


def test_schema_recommend_and_audit_v1_2_properties() -> None:
    """`devsweep schema --target recommend` and `audit` expose the new v1.2 fields."""
    res_rec = runner.invoke(app, ["schema", "--target", "recommend"])
    assert res_rec.exit_code == 0, res_rec.output
    rec_schema = json.loads(res_rec.output)
    assert "recommended_recovery_bytes" in rec_schema["properties"]

    res_audit = runner.invoke(app, ["schema", "--target", "audit"])
    assert res_audit.exit_code == 0, res_audit.output
    audit_schema = json.loads(res_audit.output)
    for key in ("disk_used_bytes", "estimated_free_bytes", "protected_bytes", "comparison", "recommendations"):
        assert key in audit_schema["properties"]
