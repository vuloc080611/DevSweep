"""Tests for DevSweep v1.4 features: config show --json and self-contained HTML audit export."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from devsweep.cli import app
from devsweep.models import (
    CacheCategory,
    FolderType,
    GlobalCacheItem,
    ScanResult,
)
from devsweep.reports import format_audit_html, normalize_export_format

runner = CliRunner()


def test_config_show_json_outputs_valid_schema(tmp_path: Path, monkeypatch) -> None:
    cfg_file = tmp_path / "devsweep.toml"
    cfg_file.write_text(
        '[clean]\ntrash = true\nmax_risk = "safe"\n\n'
        '[[custom_rules]]\nname = "unity"\ndirs = ["Library"]\nmarkers = ["ProjectSettings"]\nrisk = "regenerable"\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    res = runner.invoke(app, ["config", "show", "--json"])
    assert res.exit_code == 0
    payload = json.loads(res.stdout)
    assert payload["trash"] is True
    assert payload["max_risk"] == "safe"
    assert payload["source_path"] == str(cfg_file)
    assert len(payload["custom_rules"]) == 1
    assert payload["custom_rules"][0]["name"] == "unity"
    assert payload["custom_rules"][0]["risk"] == "regenerable"


def test_format_audit_html_escapes_and_renders_sections(tmp_path: Path) -> None:
    proj_item = ScanResult(
        path=tmp_path / "<img src=x onerror=alert(1)>" / "node_modules",
        size_bytes=5 * 1024 * 1024,
        folder_type=FolderType.NODE_MODULES,
        modified_time=datetime.now(tz=timezone.utc),
    )
    global_item = GlobalCacheItem(
        cache_id="pip",
        name="pip cache",
        category=CacheCategory.PACKAGE_MANAGER,
        path=tmp_path / "pip",
        size_bytes=2 * 1024 * 1024,
        description="pip wheel cache",
    )

    rendered = format_audit_html(
        project_items=[proj_item],
        global_items=[global_item],
        docker_items=[],
        docker_available=False,
        disk_free_bytes=50 * 1024**3,
        disk_total_bytes=512 * 1024**3,
        top_n=5,
    )
    assert "<!DOCTYPE html>" in rendered
    assert "DevSweep Disk Audit Report" in rendered
    assert "<img src=x onerror=alert(1)>" not in rendered
    assert "&lt;img src=x onerror=alert(1)&gt;" in rendered
    assert "pip cache" in rendered
    assert "Docker (offline)" in rendered


def test_audit_cli_html_output_file_and_format_guard(tmp_path: Path) -> None:
    assert normalize_export_format("html", allow_html=True) == "html"
    try:
        normalize_export_format("html", allow_html=False)
        raise AssertionError("Expected ValueError when allow_html=False")
    except ValueError:
        pass

    proj = tmp_path / "demo"
    cache = proj / "__pycache__"
    cache.mkdir(parents=True)
    (cache / "a.pyc").write_bytes(b"0" * 4096)
    out_html = tmp_path / "audit-report.html"

    with (
        patch("devsweep.cli.scan_global_caches", return_value=[]),
        patch("devsweep.cli.check_docker_available", return_value=(False, "offline")),
    ):
        res = runner.invoke(
            app,
            ["audit", str(tmp_path), "--format", "html", "--output", str(out_html), "--no-save"],
        )
    assert res.exit_code == 0
    assert out_html.is_file()
    content = out_html.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in content
    assert "__pycache__" in content
