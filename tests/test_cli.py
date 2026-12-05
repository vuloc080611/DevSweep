"""Smoke and command tests for the DevSweep CLI."""

import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from devsweep import __version__
from devsweep.cli import app
from devsweep.models import ScanResult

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


def test_cli_scan_json_multiple_paths(tmp_path: Path) -> None:
    node_modules = tmp_path / "web" / "node_modules"
    venv = tmp_path / "api" / ".venv"
    node_modules.mkdir(parents=True)
    venv.mkdir(parents=True)
    (node_modules / "bundle.js").write_bytes(b"x" * 19)
    (venv / "pyvenv.cfg").write_bytes(b"y" * 7)

    result = runner.invoke(
        app, ["scan", str(node_modules.parent), str(venv.parent), "--json", "--dry-run"]
    )

    assert result.exit_code == 0, result.output
    assert result.stderr == ""
    assert json.loads(result.stdout) == {
        "items": [
            {"path": str(node_modules.resolve()), "folder_type": "node_modules", "size_bytes": 19},
            {"path": str(venv.resolve()), "folder_type": "venv", "size_bytes": 7},
        ],
        "total_reclaimable_bytes": 26,
    }
    assert node_modules.is_dir()
    assert venv.is_dir()


@pytest.mark.parametrize("reverse_roots", [False, True])
def test_cli_scan_json_overlapping_roots(tmp_path: Path, reverse_roots: bool) -> None:
    outer = tmp_path / "node_modules"
    nested = outer / "pkg" / "node_modules"
    sibling_build = tmp_path / "node_modules-extra" / "build"
    nested.mkdir(parents=True)
    sibling_build.mkdir(parents=True)
    (nested / "dependency.js").write_bytes(b"1234567")
    (sibling_build / "output.js").write_bytes(b"123")

    roots = [str(tmp_path), str(nested.parent)]
    if reverse_roots:
        roots.reverse()
    result = runner.invoke(app, ["scan", *roots, "--json"])

    assert result.exit_code == 0, result.output
    assert result.stderr == ""
    payload = json.loads(result.stdout)
    assert {item["path"]: item["size_bytes"] for item in payload["items"]} == {
        str(outer.resolve()): 7,
        str(nested.resolve()): 7,
        str(sibling_build.resolve()): 3,
    }
    assert len(payload["items"]) == 3
    assert payload["total_reclaimable_bytes"] == 10


@pytest.mark.parametrize("reverse_roots", [False, True])
@pytest.mark.parametrize("nested_match", [False, True])
def test_cli_scan_json_directory_aliases(
    tmp_path: Path, reverse_roots: bool, nested_match: bool
) -> None:
    project = tmp_path / "Project"
    outer = project / "node_modules"
    nested = outer / "pkg" / "node_modules"
    sibling = project / "node_modules-extra" / "build"
    nested.mkdir(parents=True)
    sibling.mkdir(parents=True)
    (nested / "dependency.js").write_bytes(b"1234567")
    (sibling / "output.js").write_bytes(b"123")

    alternate = tmp_path / "project"
    aliases = alternate.exists() and alternate.samefile(project)
    first_root = tmp_path if aliases and nested_match else project
    second_root = alternate / "node_modules" / "pkg" if nested_match else alternate
    second_match = second_root / "node_modules"
    if not aliases:
        second_match.mkdir(parents=True)
        (second_match / "distinct.js").write_bytes(b"12345678901")

    same_scan_root = (
        os.path.normcase(str(first_root.resolve())) == os.path.normcase(str(second_root.resolve()))
    )
    if same_scan_root and not aliases:
        pytest.skip("The existing scanner collapses case-only scan roots on this platform")

    roots = [str(first_root), str(second_root)]
    if reverse_roots:
        roots.reverse()
    result = runner.invoke(app, ["scan", *roots, "--json"])

    assert result.exit_code == 0, result.output
    assert result.stderr == ""
    payload = json.loads(result.stdout)
    if same_scan_root:
        # The scanner can already collapse case aliases when resolving roots (e.g. Windows).
        assert sorted(item["size_bytes"] for item in payload["items"]) == [3, 7]
    elif not aliases:
        assert sorted(item["size_bytes"] for item in payload["items"]) == [3, 7, 11]
    else:
        assert sorted(item["size_bytes"] for item in payload["items"]) == (
            [3, 7, 7] if nested_match else [3, 3, 7, 7]
        )
    assert payload["total_reclaimable_bytes"] == (10 if aliases else 21)


@pytest.mark.parametrize("error_type", [FileNotFoundError, PermissionError])
def test_cli_scan_json_keeps_bytes_when_identity_is_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error_type: type[OSError]
) -> None:
    outer = tmp_path / "node_modules"
    nested = outer / "pkg" / "node_modules"
    nested.mkdir(parents=True)
    items = [
        ScanResult(outer, 7, "node_modules", datetime.now()),
        ScanResult(nested, 7, "node_modules", datetime.now()),
    ]
    original_lstat = Path.lstat

    def lstat(path: Path) -> os.stat_result:
        if path == nested:
            raise error_type(str(path))
        return original_lstat(path)

    monkeypatch.setattr("devsweep.cli.scan_paths", lambda *args, **kwargs: items)
    monkeypatch.setattr(Path, "lstat", lstat)
    result = runner.invoke(app, ["scan", str(tmp_path), "--json"])

    assert result.exit_code == 0, result.output
    assert result.stderr == ""
    payload = json.loads(result.stdout)
    assert len(payload["items"]) == 2
    assert payload["total_reclaimable_bytes"] == 14


def test_cli_scan_json_empty(tmp_path: Path) -> None:
    result = runner.invoke(app, ["scan", str(tmp_path), "--json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"items": [], "total_reclaimable_bytes": 0}


def test_cli_scan_json_missing_path(tmp_path: Path) -> None:
    result = runner.invoke(app, ["scan", str(tmp_path / "missing"), "--json"])

    assert result.exit_code == 1
    assert result.stdout == ""
    assert "Error" in result.stderr


def test_cli_scan_dry_run(tmp_path: Path) -> None:
    """Verify `devsweep scan --dry-run` displays the dry-run notice."""
    nm = tmp_path / "app" / "node_modules"
    nm.mkdir(parents=True)

    result = runner.invoke(app, ["scan", str(tmp_path), "--dry-run"])
    assert result.exit_code == 0
    assert "DRY RUN - No files will be deleted" in result.stdout
    assert nm.exists()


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
    assert "Deleted: 2 folder(s)" in confirmed.stdout
    assert "Freed space: 2.5 KB" in confirmed.stdout
    assert "Errors: 0" in confirmed.stdout
    assert not nm.exists()
    assert not venv.exists()
    assert src.exists()

    nm2 = tmp_path / "app2" / "node_modules"
    nm2.mkdir(parents=True)
    (nm2 / "bundle.js").write_bytes(b"b" * 1024)
    yes_result = runner.invoke(app, ["clean", str(tmp_path), "--yes"])
    assert yes_result.exit_code == 0
    assert "Deleted: 1 folder(s)" in yes_result.stdout
    assert "Freed space: 1 KB" in yes_result.stdout
    assert "Confirm deletion" not in yes_result.stdout
    assert not nm2.exists()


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
    assert "Deleted: 1 folder(s)" in subset_result.stdout
    assert "Freed space: 4 KB" in subset_result.stdout
    assert not nm.exists()
    assert venv.exists()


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

    result = runner.invoke(app, ["clean", str(tmp_path), "--yes"])
    assert result.exit_code == 1
    assert "Deleted: 0 folder(s)" in result.stdout
    assert "Errors: 1" in result.stdout
    assert "[Failed]" in result.stdout
    assert "Access denied" in result.stdout
    assert nm.exists()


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
    assert "Deleted: 2 folder(s)" in result.stdout
    assert not nm_a.exists()
    assert not venv_b.exists()
    assert kept_b.exists()


def test_cli_clean_empty_directory(tmp_path: Path) -> None:
    """Verify `devsweep clean` exits cleanly when no cleanable folders exist."""
    result = runner.invoke(app, ["clean", str(tmp_path)])
    assert result.exit_code == 0
    assert "No cleanable folders found" in result.stdout
