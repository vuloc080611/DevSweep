"""Zero-dependency cross-platform keyboard TUI built on Rich Live + msvcrt/termios."""

import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from rich import box
from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from devsweep.display import (
    _format_display_path,
    _format_folder_type,
    _get_age_style,
    get_console,
    get_folder_style,
    sort_scan_results,
)
from devsweep.models import ScanResult
from devsweep.utils import format_age, format_size

_SORT_MODES: tuple[str, ...] = ("size", "age", "path")


@dataclass
class TuiState:
    """Pure, testable state machine for the interactive keyboard TUI."""

    all_items: list[ScanResult]
    base_path: Path | None = None
    sort_by: str = "size"
    use_trash: bool = True
    cursor: int = 0
    selected_paths: set[Path] = field(default_factory=set)
    filter_query: str = ""
    filtering: bool = False
    confirmed: bool = False
    cancelled: bool = False
    page_size: int = 15

    @property
    def visible_items(self) -> list[ScanResult]:
        """Return filtered and sorted items currently visible in the table."""
        items = sort_scan_results(self.all_items, sort_by=self.sort_by)
        if self.filter_query.strip():
            q = self.filter_query.strip().lower()
            items = [
                item
                for item in items
                if q in str(item.path).lower() or q in _format_folder_type(item.folder_type).lower()
            ]
        return items

    def clamp_cursor(self) -> None:
        """Keep cursor index within valid bounds of visible_items."""
        count = len(self.visible_items)
        if count == 0:
            self.cursor = 0
        else:
            self.cursor = max(0, min(self.cursor, count - 1))

    @property
    def selected_items(self) -> list[ScanResult]:
        """Return selected ScanResult objects in current sort order."""
        return [
            item
            for item in sort_scan_results(self.all_items, sort_by=self.sort_by)
            if item.path in self.selected_paths
        ]

    @property
    def selected_bytes(self) -> int:
        """Return total reclaimable bytes across all selected items."""
        return sum(item.size_bytes for item in self.all_items if item.path in self.selected_paths)

    def handle_key(self, key: str) -> bool:
        """Process one normalized key event. Return False when the TUI should exit."""
        if self.filtering:
            if key in {"ENTER", "ESC"}:
                self.filtering = False
                self.clamp_cursor()
                return True
            if key == "BACKSPACE":
                self.filter_query = self.filter_query[:-1]
                self.clamp_cursor()
                return True
            if len(key) == 1 and key.isprintable():
                self.filter_query += key
                self.clamp_cursor()
            return True

        visible = self.visible_items
        if key in {"UP", "k"}:
            if visible:
                self.cursor = (self.cursor - 1) % len(visible)
            return True
        if key in {"DOWN", "j"}:
            if visible:
                self.cursor = (self.cursor + 1) % len(visible)
            return True
        if key == "SPACE":
            if visible:
                target = visible[self.cursor].path
                if target in self.selected_paths:
                    self.selected_paths.remove(target)
                else:
                    self.selected_paths.add(target)
            return True
        if key == "a":
            self.selected_paths.update(item.path for item in visible)
            return True
        if key == "n":
            self.selected_paths.clear()
            return True
        if key == "o":
            now = datetime.now(tz=timezone.utc)
            self.selected_paths = {
                item.path
                for item in visible
                if (now - item.activity_time).total_seconds() >= 30 * 86400
            }
            return True
        if key == "s":
            idx = _SORT_MODES.index(self.sort_by) if self.sort_by in _SORT_MODES else 0
            self.sort_by = _SORT_MODES[(idx + 1) % len(_SORT_MODES)]
            self.clamp_cursor()
            return True
        if key == "t":
            self.use_trash = not self.use_trash
            return True
        if key == "/":
            self.filtering = True
            return True
        if key in {"ENTER", "d"}:
            self.confirmed = True
            return False
        if key in {"q", "ESC", "CTRL_C"}:
            self.cancelled = True
            return False
        return True


def render_tui(state: TuiState) -> Group:
    """Render the current TUI state as a Rich Group for Live display."""
    visible = state.visible_items
    state.clamp_cursor()
    total_visible = len(visible)

    # Windowed slice around cursor for large workspaces
    half = state.page_size // 2
    start = max(0, state.cursor - half)
    end = min(total_visible, start + state.page_size)
    if end - start < state.page_size:
        start = max(0, end - state.page_size)
    window = visible[start:end]

    mode_text = Text("TRASH (recoverable)", style="bold green") if state.use_trash else Text(
        "PERMANENT DELETE", style="bold red"
    )
    header = Text.assemble(
        ("DevSweep Interactive TUI   ", "bold cyan"),
        ("Sort: ", "bold"),
        (state.sort_by.upper(), "bold yellow"),
        ("   |   Mode: ", "dim"),
    )
    header.append_text(mode_text)
    if state.filtering or state.filter_query:
        cursor_mark = "_" if state.filtering else ""
        header.append(f"   |   Filter: /{state.filter_query}{cursor_mark}", style="bold magenta")

    table = Table(
        box=box.ROUNDED,
        header_style="bold white",
        border_style="bright_black",
        expand=False,
    )
    table.add_column("", width=2, no_wrap=True)
    table.add_column("Sel", justify="center", no_wrap=True)
    table.add_column("Path", style="white", overflow="fold")
    table.add_column("Type", no_wrap=True)
    table.add_column("Age", justify="right", no_wrap=True)
    table.add_column("Size", justify="right", style="bold green", no_wrap=True)

    now = datetime.now(tz=timezone.utc)
    for offset, item in enumerate(window):
        idx = start + offset
        is_current = idx == state.cursor
        is_selected = item.path in state.selected_paths
        pointer = Text(">", style="bold cyan") if is_current else Text(" ")
        sel = Text("[x]", style="bold green") if is_selected else Text("[ ]", style="dim")
        display_path = _format_display_path(item.path, state.base_path)
        type_label = _format_folder_type(item.folder_type)
        type_style = get_folder_style(item.folder_type)
        activity_dt = item.activity_time

        table.add_row(
            pointer,
            sel,
            Text(display_path, style="bold white" if is_current else "white"),
            Text(type_label, style=type_style),
            Text(format_age(activity_dt, now=now), style=_get_age_style(activity_dt, now)),
            Text(format_size(item.size_bytes), style="bold green"),
            style="on grey15" if is_current else "",
        )

    if not window:
        table.add_row("", "", Text("(No matching folders)", style="dim"), "", "", "")

    footer_stats = Text.assemble(
        ("Selected: ", "bold"),
        (f"{len(state.selected_paths)}/{len(state.all_items)}", "bold cyan"),
        ("   |   Reclaimable: ", "dim"),
        (format_size(state.selected_bytes), "bold green"),
        (f"   |   Showing {len(window)}/{total_visible}", "dim"),
    )
    controls = Text(
        "Keys: ↑/↓ (j/k) move | Space toggle | a all | o stale(>30d) | n none | "
        "s sort | t trash/perm | / filter | Enter confirm | q quit",
        style="dim",
    )

    return Group(
        Panel(header, border_style="cyan", box=box.ROUNDED, expand=False),
        table,
        footer_stats,
        controls,
    )


def read_key() -> str:
    """Read a normalized keypress across Windows, macOS, and Linux."""
    if sys.platform == "win32":
        import msvcrt

        ch = msvcrt.getwch()
        if ch == "\x03":
            return "CTRL_C"
        if ch == "\x1b":
            return "ESC"
        if ch in {"\r", "\n"}:
            return "ENTER"
        if ch == "\x08":
            return "BACKSPACE"
        if ch == " ":
            return "SPACE"
        if ch in {"\x00", "\xe0"}:
            ext = msvcrt.getwch()
            if ext == "H":
                return "UP"
            if ext == "P":
                return "DOWN"
            return ""
        return ch

    import termios
    import tty

    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
        if ch == "\x03":
            return "CTRL_C"
        if ch in {"\r", "\n"}:
            return "ENTER"
        if ch in {"\x7f", "\x08"}:
            return "BACKSPACE"
        if ch == " ":
            return "SPACE"
        if ch == "\x1b":
            seq = sys.stdin.read(2)
            if seq == "[A":
                return "UP"
            if seq == "[B":
                return "DOWN"
            return "ESC"
        return ch
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)


def is_interactive_tty() -> bool:
    """Return True when both stdin and stdout are attached to an interactive terminal."""
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except OSError:
        return False


def run_tui_selector(
    results: Sequence[ScanResult],
    *,
    console: Console | None = None,
    base_path: Path | None = None,
    sort_by: str = "size",
    use_trash: bool = True,
) -> tuple[list[ScanResult], bool]:
    """Run the full keyboard TUI selector and return (selected_items, use_trash)."""
    active_console = console or get_console()
    state = TuiState(
        all_items=list(results),
        base_path=base_path,
        sort_by=sort_by,
        use_trash=use_trash,
    )
    if not state.all_items:
        return [], use_trash

    with Live(
        render_tui(state),
        console=active_console,
        refresh_per_second=12,
        transient=True,
    ) as live:
        while True:
            key = read_key()
            keep_running = state.handle_key(key)
            live.update(render_tui(state))
            if not keep_running:
                break

    if state.cancelled or not state.confirmed:
        return [], state.use_trash
    return state.selected_items, state.use_trash
