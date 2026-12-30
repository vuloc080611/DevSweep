"""Unit and CLI tests for DevSweep's cross-platform keyboard TUI."""

from datetime import datetime, timedelta, timezone
from io import StringIO
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from devsweep.cli import app
from devsweep.models import FolderType, ScanResult
from devsweep.tui import TuiState, render_tui, run_tui_selector

runner = CliRunner()


def _sample_items(tmp_path: Path) -> list[ScanResult]:
    now = datetime.now(tz=timezone.utc)
    return [
        ScanResult(
            path=tmp_path / "web" / "node_modules",
            size_bytes=5000,
            folder_type=FolderType.NODE_MODULES,
            modified_time=now - timedelta(days=2),
        ),
        ScanResult(
            path=tmp_path / "legacy" / ".venv",
            size_bytes=2000,
            folder_type=FolderType.VENV,
            modified_time=now - timedelta(days=60),
        ),
        ScanResult(
            path=tmp_path / "rust_app" / "target",
            size_bytes=8000,
            folder_type=FolderType.RUST_TARGET,
            modified_time=now - timedelta(days=45),
        ),
    ]


def test_tui_state_navigation_selection_sort_filter_and_trash(tmp_path: Path) -> None:
    """Verify every TUI keybinding updates state deterministically."""
    items = _sample_items(tmp_path)
    state = TuiState(all_items=items, base_path=tmp_path, sort_by="size", use_trash=True)

    # Sorted by size descending: target (8000), node_modules (5000), .venv (2000)
    assert [i.size_bytes for i in state.visible_items] == [8000, 5000, 2000]

    # Move down, toggle selection with SPACE
    assert state.handle_key("DOWN") is True
    assert state.cursor == 1
    assert state.handle_key("SPACE") is True
    assert state.selected_bytes == 5000

    # Toggle Trash -> Permanent -> Trash
    assert state.handle_key("t") is True
    assert state.use_trash is False
    assert state.handle_key("t") is True
    assert state.use_trash is True

    # Select stale (>30d): should pick legacy/.venv and rust_app/target
    assert state.handle_key("o") is True
    assert state.selected_bytes == 10000

    # Select none, then select all
    assert state.handle_key("n") is True
    assert state.selected_bytes == 0
    assert state.handle_key("a") is True
    assert state.selected_bytes == 15000

    # Cycle sort: size -> age -> path -> size
    assert state.handle_key("s") is True
    assert state.sort_by == "age"
    assert state.visible_items[0].path.name == ".venv"
    assert state.handle_key("s") is True
    assert state.sort_by == "path"

    # Live search filter
    assert state.handle_key("/") is True
    assert state.filtering is True
    for ch in "venv":
        assert state.handle_key(ch) is True
    assert len(state.visible_items) == 1
    assert state.handle_key("BACKSPACE") is True
    assert state.filter_query == "ven"
    assert state.handle_key("ENTER") is True
    assert state.filtering is False

    # Confirm exits loop
    assert state.handle_key("ENTER") is False
    assert state.confirmed is True


def test_tui_render_and_run_selector_with_mock_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify render_tui and run_tui_selector execute cleanly with simulated keypresses."""
    items = _sample_items(tmp_path)
    state = TuiState(all_items=items, base_path=tmp_path)

    buf = StringIO()
    console = Console(file=buf, no_color=True, width=120)
    console.print(render_tui(state))
    rendered = buf.getvalue()
    assert "DevSweep Interactive TUI" in rendered
    assert "TRASH (recoverable)" in rendered
    assert "rust_app" in rendered

    keys = iter(["SPACE", "t", "ENTER"])
    monkeypatch.setattr("devsweep.tui.read_key", lambda: next(keys))
    selected, use_trash = run_tui_selector(items, console=console, base_path=tmp_path)
    assert len(selected) == 1
    assert selected[0].size_bytes == 8000
    assert use_trash is False

    # Quit returns empty selection
    monkeypatch.setattr("devsweep.tui.read_key", lambda: "q")
    cancelled, _ = run_tui_selector(items, console=console, base_path=tmp_path)
    assert cancelled == []


@pytest.mark.bare_names
def test_cli_tui_command_dry_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify `devsweep tui --dry-run` works end-to-end."""
    nm = tmp_path / "web" / "node_modules"
    nm.mkdir(parents=True)
    (nm / "pkg.js").write_bytes(b"a" * 1024)

    keys = iter(["SPACE", "ENTER"])
    monkeypatch.setattr("devsweep.tui.read_key", lambda: next(keys))

    res = runner.invoke(app, ["tui", str(tmp_path), "--dry-run", "--no-color"])
    assert res.exit_code == 0
    assert "Dry-Run TUI Selection Summary" in res.stdout
    assert nm.exists()
