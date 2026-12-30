"""Edge-case tests covering Unicode paths, empty folders, flags, and packaging metadata."""

import re
from io import StringIO
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from devsweep import __version__
from devsweep.cli import app
from devsweep.display import get_icon, multi_path_scan_progress, show_error
from devsweep.scanner import scan_directory

runner = CliRunner()


def test_version_flag_and_package_metadata_consistency() -> None:
    """Verify `--version`, `-V`, and pyproject.toml version stay in sync."""
    pyproject_text = Path("pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([^"]+)"', pyproject_text, re.MULTILINE)
    assert match is not None
    assert match.group(1) == __version__
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__) is not None

    long_flag = runner.invoke(app, ["--version"])
    assert long_flag.exit_code == 0
    assert __version__ in long_flag.stdout

    short_flag = runner.invoke(app, ["-V"])
    assert short_flag.exit_code == 0
    assert __version__ in short_flag.stdout


@pytest.mark.bare_names
def test_unicode_and_spaces_in_project_paths(tmp_path: Path) -> None:
    """Verify scanner and cleaner handle Unicode (Vietnamese) and spaces safely."""
    vn_project = tmp_path / "Dự án Mới (2026)" / "node_modules"
    spaced_project = tmp_path / "my app with spaces" / ".venv"
    vn_project.mkdir(parents=True)
    spaced_project.mkdir(parents=True)
    (vn_project / "tệp.js").write_bytes(b"u" * 512)
    (spaced_project / "pyvenv.cfg").write_bytes(b"c" * 256)

    found = scan_directory(tmp_path)
    assert {item.path for item in found} == {vn_project, spaced_project}

    clean_res = runner.invoke(app, ["clean", str(tmp_path), "--yes"])
    assert clean_res.exit_code == 0
    assert "Moved to the holding area: 2 folder(s)" in clean_res.stdout
    assert not vn_project.exists()
    assert not spaced_project.exists()


@pytest.mark.bare_names
def test_empty_zero_byte_cleanable_folder(tmp_path: Path) -> None:
    """Verify empty 0-byte cleanable directories are discovered and cleaned cleanly."""
    empty_nm = tmp_path / "empty_app" / "node_modules"
    empty_nm.mkdir(parents=True)

    results = scan_directory(tmp_path)
    assert len(results) == 1
    assert results[0].size_bytes == 0

    clean_res = runner.invoke(app, ["clean", str(tmp_path), "--yes"])
    assert clean_res.exit_code == 0
    assert "Moved to the holding area: 1 folder(s)" in clean_res.stdout
    assert "folder(s), 0 B" in clean_res.stdout
    assert "devsweep undo" in clean_res.stdout
    assert not empty_nm.exists()


def test_cli_multi_path_error_and_directory_ignore_file(tmp_path: Path) -> None:
    """Verify partial invalid multi-path input and directory `--ignore-file` fail gracefully."""
    valid_dir = tmp_path / "valid"
    valid_dir.mkdir()

    bad_multi = runner.invoke(app, ["scan", str(valid_dir), str(tmp_path / "missing")])
    assert bad_multi.exit_code == 1
    assert "Error" in bad_multi.stdout
    assert "Hint:" in bad_multi.stdout

    dir_ignore = runner.invoke(app, ["scan", str(valid_dir), "--ignore-file", str(valid_dir)])
    assert dir_ignore.exit_code == 1
    assert "Error" in dir_ignore.stdout
    assert "Hint:" in dir_ignore.stdout


def test_cli_max_depth_zero_and_docker_help(tmp_path: Path) -> None:
    """Verify `--max-depth 0` returns empty cleanly and Docker help displays examples."""
    (tmp_path / "node_modules").mkdir()
    zero_res = runner.invoke(app, ["scan", str(tmp_path), "--max-depth", "0"])
    assert zero_res.exit_code == 0
    assert "No cleanable folders found" in zero_res.stdout

    for cmd in (["docker", "--help"], ["docker", "scan", "--help"], ["docker", "clean", "--help"]):
        help_res = runner.invoke(app, cmd)
        assert help_res.exit_code == 0
        assert "Examples:" in help_res.stdout


def test_multi_path_progress_icons_and_error_hint(tmp_path: Path) -> None:
    """Verify multi-path progress bar, ASCII icon fallback, and error panel with hint."""
    buf = StringIO()
    plain_console = Console(file=buf, no_color=True, width=100, highlight=False)

    assert get_icon("error", plain_console) == "[ERR]"
    with multi_path_scan_progress(2, plain_console) as on_root:
        on_root(tmp_path / "[first]", 1, 2)
        on_root(tmp_path / "[second]", 2, 2)

    show_error("Disk error", console=plain_console, hint="Retry with elevated permissions.")
    output = buf.getvalue()
    assert "Error: Disk error" in output
    assert "Hint: Retry with elevated permissions." in output
