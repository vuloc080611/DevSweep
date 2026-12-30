"""Smoke and command tests for the DevSweep CLI."""

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from devsweep import __version__
from devsweep.cli import app

runner = CliRunner()
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _plain(text: str) -> str:
    return ANSI_RE.sub("", text)


def test_cli_help() -> None:
    """Verify that `devsweep --help` displays help text and available commands."""
    result = runner.invoke(app, ["--help"])
    output = _plain(result.stdout)
    assert result.exit_code == 0
    assert "DevSweep" in output or "devsweep" in output
    assert "version" in output
    assert "scan" in output
    assert "clean" in output
    assert "--no-color" in output
    assert "Examples:" in output


def test_cli_clean_help() -> None:
    """Verify `devsweep clean --help` documents dry-run, interactive, and yes flags."""
    result = runner.invoke(app, ["clean", "--help"])
    output = _plain(result.stdout)
    assert result.exit_code == 0
    assert "--dry-run" in output
    assert "--interactive" in output
    assert "--yes" in output
    assert "Examples:" in output


def test_cli_version() -> None:
    """Verify that `devsweep version` prints the current package version."""
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert __version__ in result.stdout


@pytest.mark.bare_names
def test_cli_scan_directory(tmp_path: Path) -> None:
    """Verify `devsweep scan <path>` renders a Rich table with cleanable folder types."""
    (tmp_path / "src").mkdir()
    nm = tmp_path / "app" / "node_modules"
    nm.mkdir(parents=True)
    (nm / "bundle.js").write_bytes(b"x" * 2048)
    (tmp_path / "api" / ".venv").mkdir(parents=True)

    result = runner.invoke(app, ["scan", str(tmp_path)])
    assert result.exit_code == 0
    assert "Path" in result.stdout
    assert "Type" in result.stdout
    assert "Size" in result.stdout
    assert "node_modules" in result.stdout
    assert "venv" in result.stdout
    assert "Folders found: 2" in result.stdout
    assert "2 KB" in result.stdout
    assert "src" not in result.stdout


def test_cli_scan_dry_run(tmp_path: Path) -> None:
    """Verify `devsweep scan --dry-run` displays the dry-run notice."""
    nm = tmp_path / "app" / "node_modules"
    nm.mkdir(parents=True)

    result = runner.invoke(app, ["scan", str(tmp_path), "--dry-run"])
    assert result.exit_code == 0
    assert "DRY RUN - No files will be deleted" in result.stdout
    assert nm.exists()


@pytest.mark.bare_names
def test_cli_scan_no_color_options(tmp_path: Path) -> None:
    """Verify `--no-color` works on both root CLI and `scan` subcommand."""
    (tmp_path / "app" / "dist").mkdir(parents=True)

    subcommand_result = runner.invoke(app, ["scan", str(tmp_path), "--no-color"])
    assert subcommand_result.exit_code == 0
    assert "dist" in subcommand_result.stdout
    assert "\x1b[" not in subcommand_result.stdout

    root_result = runner.invoke(app, ["--no-color", "scan", str(tmp_path)])
    assert root_result.exit_code == 0
    assert "dist" in root_result.stdout
    assert "\x1b[" not in root_result.stdout


def test_cli_scan_empty_directory(tmp_path: Path) -> None:
    """Verify `devsweep scan <path>` handles an empty directory cleanly."""
    result = runner.invoke(app, ["scan", str(tmp_path)])
    assert result.exit_code == 0
    assert "0" in result.stdout
    assert "No cleanable folders found" in result.stdout


def test_cli_scan_missing_path(tmp_path: Path) -> None:
    """Verify `devsweep scan` fails cleanly when the path does not exist."""
    result = runner.invoke(app, ["scan", str(tmp_path / "missing")])
    assert result.exit_code == 1
    assert "Error" in result.stdout


def test_cli_scan_file_path(tmp_path: Path) -> None:
    """Verify `devsweep scan` fails cleanly when given a file instead of a directory."""
    target_file = tmp_path / "sample.txt"
    target_file.write_text("hi", encoding="utf-8")

    result = runner.invoke(app, ["scan", str(target_file)])
    assert result.exit_code == 1
    assert "Error" in result.stdout


@pytest.mark.bare_names
def test_cli_clean_dry_run_and_interactive(tmp_path: Path) -> None:
    """Verify `devsweep clean --dry-run` previews without prompting or deleting."""
    nm = tmp_path / "app" / "node_modules"
    nm.mkdir(parents=True)
    (nm / "pkg.json").write_text("{}", encoding="utf-8")

    result = runner.invoke(app, ["clean", str(tmp_path), "--dry-run"])
    assert result.exit_code == 0
    assert "DRY RUN - No files will be deleted" in result.stdout
    assert "node_modules" in result.stdout
    assert nm.exists()

    interactive_result = runner.invoke(
        app,
        ["clean", str(tmp_path), "--dry-run", "--interactive"],
        input="all\ndone\n",
    )
    assert interactive_result.exit_code == 0
    assert "DRY RUN - No files will be deleted" in interactive_result.stdout
    assert "Dry-Run Selection Summary" in interactive_result.stdout
    assert nm.exists()


@pytest.mark.bare_names
def test_cli_clean_confirmation_and_yes_flag(tmp_path: Path) -> None:
    """Verify `devsweep clean` deletes confirmed folders and skips prompt with `--yes`."""
    nm = tmp_path / "app" / "node_modules"
    venv = tmp_path / "api" / ".venv"
    src = tmp_path / "app" / "src"
    nm.mkdir(parents=True)
    venv.mkdir(parents=True)
    src.mkdir(parents=True)
    (nm / "big.bin").write_bytes(b"a" * 2048)
    (venv / "pyvenv.cfg").write_bytes(b"v" * 512)

    declined = runner.invoke(app, ["clean", str(tmp_path)], input="n\n")
    assert declined.exit_code == 0
    assert "Cleanup cancelled." in declined.stdout
    assert nm.exists()
    assert venv.exists()

    confirmed = runner.invoke(app, ["clean", str(tmp_path)], input="y\n")
    assert confirmed.exit_code == 0
    assert "Moved to the holding area: 2 folder(s)" in confirmed.stdout
    assert "folder(s), 2.5 KB" in confirmed.stdout
    assert "devsweep undo" in confirmed.stdout
    assert "Errors: 0" in confirmed.stdout
    assert not nm.exists()
    assert not venv.exists()
    assert src.exists()

    nm2 = tmp_path / "app2" / "node_modules"
    nm2.mkdir(parents=True)
    (nm2 / "bundle.js").write_bytes(b"b" * 1024)
    yes_result = runner.invoke(app, ["clean", str(tmp_path), "--yes"])
    assert yes_result.exit_code == 0
    assert "Moved to the holding area: 1 folder(s)" in yes_result.stdout
    assert "folder(s), 1 KB" in yes_result.stdout
    assert "devsweep undo" in yes_result.stdout
    assert "Confirm deletion" not in yes_result.stdout
    assert not nm2.exists()


@pytest.mark.bare_names
def test_cli_clean_interactive_subset_and_cancel(tmp_path: Path) -> None:
    """Verify interactive clean deletes only the selected items or cancels cleanly."""
    nm = tmp_path / "app" / "node_modules"
    venv = tmp_path / "api" / ".venv"
    nm.mkdir(parents=True)
    venv.mkdir(parents=True)
    (nm / "big.bin").write_bytes(b"a" * 4096)
    (venv / "pyvenv.cfg").write_bytes(b"v" * 100)

    cancel_result = runner.invoke(
        app,
        ["clean", str(tmp_path), "-i"],
        input="q\n",
    )
    assert cancel_result.exit_code == 0
    assert "No folders selected." in cancel_result.stdout
    assert nm.exists()
    assert venv.exists()

    subset_result = runner.invoke(
        app,
        ["clean", str(tmp_path), "-i"],
        input="1\ndone\ny\n",
    )
    assert subset_result.exit_code == 0
    assert "Moved to the holding area: 1 folder(s)" in subset_result.stdout
    assert "folder(s), 4 KB" in subset_result.stdout
    assert "devsweep undo" in subset_result.stdout
    assert not nm.exists()
    assert venv.exists()


@pytest.mark.bare_names
def test_cli_clean_reports_permission_errors_with_nonzero_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify `devsweep clean` reports deletion errors clearly and exits with code 1."""
    nm = tmp_path / "app" / "node_modules"
    nm.mkdir(parents=True)
    (nm / "locked.js").write_bytes(b"x" * 1024)

    def fail_rmtree(path: Path | str, *args: Any, **kwargs: Any) -> None:
        raise PermissionError("Access denied")

    monkeypatch.setattr(shutil, "rmtree", fail_rmtree)

    result = runner.invoke(app, ["clean", str(tmp_path), "--yes", "--permanent"])
    assert result.exit_code == 1
    assert "Deleted: 0 folder(s)" in result.stdout
    assert "Errors: 1" in result.stdout
    assert "[Failed]" in result.stdout
    assert "Access denied" in result.stdout
    assert nm.exists()


@pytest.mark.bare_names
def test_cli_scan_multiple_paths_depth_and_exclude(tmp_path: Path) -> None:
    """Verify `devsweep scan` supports multiple paths, --max-depth, and --exclude."""
    dir_a = tmp_path / "dir_a"
    dir_b = tmp_path / "dir_b"
    nm_a = dir_a / "node_modules"
    deep_a = dir_a / "nested" / "app" / "dist"
    venv_b = dir_b / ".venv"
    skip_b = dir_b / "skip_me" / "build"

    for p in (nm_a, deep_a, venv_b, skip_b):
        p.mkdir(parents=True)

    result = runner.invoke(
        app,
        ["scan", str(dir_a), str(dir_b), "--max-depth", "2", "--exclude", "*skip*"],
    )
    assert result.exit_code == 0
    assert "Folders found: 2" in result.stdout
    assert "node_modules" in result.stdout
    assert "venv" in result.stdout
    assert "dist" not in result.stdout
    assert "skip_me" not in result.stdout


@pytest.mark.bare_names
def test_cli_scan_smart_home_tilde(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify `devsweep scan ~` performs smart home directory scanning."""
    fake_home = tmp_path / "fake_home"
    (fake_home / "Projects" / "web_sample" / "node_modules").mkdir(parents=True)
    (fake_home / "AppData" / "ignored_cache" / "node_modules").mkdir(parents=True)

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.setenv("HOME", str(fake_home))

    result = runner.invoke(app, ["scan", "~"])
    assert result.exit_code == 0
    assert "Smart home scan:" in result.stdout
    assert "Folders found: 1" in result.stdout
    assert "web_sample" in result.stdout
    assert "ignored_cache" not in result.stdout


@pytest.mark.bare_names
def test_cli_clean_multiple_paths_with_exclude(tmp_path: Path) -> None:
    """Verify `devsweep clean` cleans across multiple roots while respecting --exclude."""
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    nm_a = dir_a / "node_modules"
    venv_b = dir_b / ".venv"
    kept_b = dir_b / "kept" / "dist"

    for p in (nm_a, venv_b, kept_b):
        p.mkdir(parents=True)

    result = runner.invoke(
        app,
        ["clean", str(dir_a), str(dir_b), "--exclude", "kept", "--yes"],
    )
    assert result.exit_code == 0
    assert "Moved to the holding area: 2 folder(s)" in result.stdout
    assert not nm_a.exists()
    assert not venv_b.exists()
    assert kept_b.exists()


def test_cli_clean_empty_directory(tmp_path: Path) -> None:
    """Verify `devsweep clean` exits cleanly when no cleanable folders exist."""
    result = runner.invoke(app, ["clean", str(tmp_path)])
    assert result.exit_code == 0
    assert "No cleanable folders found" in result.stdout


@pytest.mark.bare_names
def test_cli_scan_json_output_and_empty_state(tmp_path: Path) -> None:
    """Verify `devsweep scan --json` emits pure machine-readable JSON without Rich banners."""
    empty_res = runner.invoke(app, ["scan", str(tmp_path), "--json"])
    assert empty_res.exit_code == 0
    empty_payload = json.loads(empty_res.stdout)
    assert empty_payload["count"] == 0
    assert empty_payload["total_reclaimable_bytes"] == 0
    assert empty_payload["items"] == []

    nm = tmp_path / "web" / "node_modules"
    venv = tmp_path / "api" / ".venv"
    nm.mkdir(parents=True)
    venv.mkdir(parents=True)
    (nm / "bundle.js").write_bytes(b"a" * 3072)
    (venv / "pyvenv.cfg").write_bytes(b"b" * 1024)

    res = runner.invoke(app, ["scan", str(tmp_path), "--dry-run", "--json"])
    assert res.exit_code == 0
    assert "\x1b[" not in res.stdout
    payload = json.loads(res.stdout)
    assert payload["targets"] == [str(tmp_path.resolve())]
    assert payload["count"] == 2
    assert payload["total_reclaimable_bytes"] == 4096
    assert payload["total_reclaimable_human"] == "4 KB"
    assert len(payload["items"]) == 2
    assert payload["items"][0]["path"] == str(nm.resolve())
    assert payload["items"][0]["folder_type"] == "node_modules"
    assert payload["items"][0]["size_bytes"] == 3072
    assert payload["items"][1]["folder_type"] == "venv"
    assert payload["items"][1]["size_bytes"] == 1024


@pytest.mark.bare_names
def test_cli_scan_json_output_file(tmp_path: Path) -> None:
    """Verify `scan --json --output FILE` writes the same report to disk and keeps stdout clean."""
    nm = tmp_path / "web" / "node_modules"
    nm.mkdir(parents=True)
    (nm / "bundle.js").write_bytes(b"a" * 3072)
    report = tmp_path / "reports" / "scan.json"

    res = runner.invoke(app, ["scan", str(tmp_path), "--json", "--output", str(report)])
    assert res.exit_code == 0
    assert res.stdout.strip() == ""
    assert "Report written to" in _plain(res.output)

    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["targets"] == [str(tmp_path.resolve())]
    assert payload["count"] == 1
    assert payload["total_reclaimable_bytes"] == 3072
    assert payload["items"][0]["path"] == str(nm.resolve())
    assert payload["items"][0]["folder_type"] == "node_modules"


def test_cli_scan_output_needs_json(tmp_path: Path) -> None:
    """Verify `--output` without `--json` is refused instead of writing a half report."""
    report = tmp_path / "scan.json"
    res = runner.invoke(app, ["scan", str(tmp_path), "--output", str(report)])
    assert res.exit_code == 2
    assert "--output needs --json" in _plain(res.output)
    assert not report.exists()


@pytest.mark.bare_names
def test_cli_scan_and_clean_with_type_filter(tmp_path: Path) -> None:
    """Verify repeatable `--type` filters work on scan, scan --json, and clean."""
    nm = tmp_path / "web" / "node_modules"
    pycache = tmp_path / "api" / "__pycache__"
    dist = tmp_path / "web" / "dist"
    venv = tmp_path / "api" / ".venv"
    for p in (nm, pycache, dist, venv):
        p.mkdir(parents=True)
    (nm / "pkg.js").write_bytes(b"a" * 1024)
    (pycache / "mod.pyc").write_bytes(b"b" * 512)
    (dist / "out.js").write_bytes(b"c" * 2048)

    scan_res = runner.invoke(
        app,
        ["scan", str(tmp_path), "--type", "node_modules", "--type", "pycache", "--json"],
    )
    assert scan_res.exit_code == 0
    payload = json.loads(scan_res.stdout)
    assert payload["count"] == 2
    assert {item["folder_type"] for item in payload["items"]} == {"node_modules", "__pycache__"}

    clean_res = runner.invoke(
        app,
        ["clean", str(tmp_path), "-t", "pycache,dist", "--yes"],
    )
    assert clean_res.exit_code == 0
    assert "Moved to the holding area: 2 folder(s)" in clean_res.stdout
    assert not pycache.exists()
    assert not dist.exists()
    assert nm.exists()
    assert venv.exists()

    bad_res = runner.invoke(app, ["scan", str(tmp_path), "--type", "invalid_category"])
    assert bad_res.exit_code == 1
    assert "Unknown folder type" in bad_res.stdout
    assert "Hint:" in bad_res.stdout


@pytest.mark.bare_names
def test_cli_scan_with_min_size_filter(tmp_path: Path) -> None:
    """Verify `--min-size` keeps only folders at least that large and rejects bad values."""
    small = tmp_path / "a" / "node_modules"
    big = tmp_path / "b" / "node_modules"
    for p in (small, big):
        p.mkdir(parents=True)
    (small / "tiny.js").write_bytes(b"a" * 100)
    (big / "large.js").write_bytes(b"b" * 2_000_000)

    all_res = runner.invoke(app, ["scan", str(tmp_path), "--json"])
    assert all_res.exit_code == 0
    assert json.loads(all_res.stdout)["count"] == 2

    filtered_res = runner.invoke(app, ["scan", str(tmp_path), "--min-size", "1MB", "--json"])
    assert filtered_res.exit_code == 0
    payload = json.loads(filtered_res.stdout)
    assert payload["count"] == 1
    assert payload["items"][0]["path"].endswith("node_modules")
    assert payload["items"][0]["size_bytes"] == 2_000_000

    too_big_res = runner.invoke(app, ["scan", str(tmp_path), "--min-size", "1GB", "--json"])
    assert too_big_res.exit_code == 0
    assert json.loads(too_big_res.stdout)["count"] == 0

    bad_res = runner.invoke(app, ["scan", str(tmp_path), "--min-size", "abc"])
    assert bad_res.exit_code == 1
    assert "Invalid size" in bad_res.stdout
    assert "Hint:" in bad_res.stdout

@pytest.mark.bare_names
def test_cli_clean_with_min_size_filter(tmp_path: Path) -> None:
    """Verify `clean --min-size` deletes only folders at least that large."""
    small = tmp_path / "a" / "node_modules"
    big = tmp_path / "b" / "node_modules"
    for p in (small, big):
        p.mkdir(parents=True)
    (small / "tiny.js").write_bytes(b"a" * 100)
    (big / "large.js").write_bytes(b"b" * 2_000_000)

    dry_res = runner.invoke(app, ["clean", str(tmp_path), "--min-size", "1MB", "--dry-run"])
    assert dry_res.exit_code == 0
    assert small.exists()
    assert big.exists()

    clean_res = runner.invoke(app, ["clean", str(tmp_path), "--min-size", "1MB", "--yes"])
    assert clean_res.exit_code == 0
    assert not big.exists()
    assert small.exists()

    bad_res = runner.invoke(app, ["clean", str(tmp_path), "--min-size", "abc", "--yes"])
    assert bad_res.exit_code == 1
    assert "Invalid size" in bad_res.stdout
    assert small.exists()


@pytest.mark.bare_names
def test_cli_scan_with_max_size_filter(tmp_path: Path) -> None:
    """Verify `--max-size` keeps only folders at most that large and rejects bad values."""
    small = tmp_path / "a" / "node_modules"
    big = tmp_path / "b" / "node_modules"
    for p in (small, big):
        p.mkdir(parents=True)
    (small / "tiny.js").write_bytes(b"a" * 100)
    (big / "large.js").write_bytes(b"b" * 2_000_000)

    all_res = runner.invoke(app, ["scan", str(tmp_path), "--json"])
    assert all_res.exit_code == 0
    assert json.loads(all_res.stdout)["count"] == 2

    filtered_res = runner.invoke(app, ["scan", str(tmp_path), "--max-size", "1MB", "--json"])
    assert filtered_res.exit_code == 0
    payload = json.loads(filtered_res.stdout)
    assert payload["count"] == 1
    assert payload["items"][0]["path"].endswith("node_modules")
    assert payload["items"][0]["size_bytes"] == 100

    too_small_res = runner.invoke(app, ["scan", str(tmp_path), "--max-size", "50B", "--json"])
    assert too_small_res.exit_code == 0
    assert json.loads(too_small_res.stdout)["count"] == 0

    bad_res = runner.invoke(app, ["scan", str(tmp_path), "--max-size", "abc"])
    assert bad_res.exit_code == 1
    assert "Invalid size" in bad_res.stdout
    assert "Hint:" in bad_res.stdout


def test_cli_scan_min_size_greater_than_max_size_errors(tmp_path: Path) -> None:
    """Verify a minimum larger than the maximum is rejected with a hint."""
    node_modules = tmp_path / "node_modules"
    node_modules.mkdir()
    (node_modules / "pkg.js").write_bytes(b"a" * 100)

    result = runner.invoke(
        app,
        ["scan", str(tmp_path), "--min-size", "500MB", "--max-size", "10MB"],
    )
    assert result.exit_code == 1
    output = _plain(result.stdout)
    assert "--min-size" in output
    assert "--max-size" in output


@pytest.mark.bare_names
def test_cli_clean_with_max_size_filter(tmp_path: Path) -> None:
    """Verify `clean --max-size` deletes only folders at most that large."""
    small = tmp_path / "a" / "node_modules"
    big = tmp_path / "b" / "node_modules"
    for p in (small, big):
        p.mkdir(parents=True)
    (small / "tiny.js").write_bytes(b"a" * 100)
    (big / "large.js").write_bytes(b"b" * 2_000_000)

    dry_res = runner.invoke(app, ["clean", str(tmp_path), "--max-size", "1MB", "--dry-run"])
    assert dry_res.exit_code == 0
    assert small.exists()
    assert big.exists()

    clean_res = runner.invoke(app, ["clean", str(tmp_path), "--max-size", "1MB", "--yes"])
    assert clean_res.exit_code == 0
    assert not small.exists()
    assert big.exists()

    bad_res = runner.invoke(app, ["clean", str(tmp_path), "--max-size", "abc", "--yes"])
    assert bad_res.exit_code == 1
    assert "Invalid size" in bad_res.stdout
    assert big.exists()
