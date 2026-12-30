"""Zero-dependency cross-platform keyboard TUI (single-view & 4-tab Universal TUI)."""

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
    RISK_STYLES,
    _format_display_path,
    _format_folder_type,
    _get_age_style,
    get_console,
    get_folder_style,
    sort_scan_results,
)
from devsweep.models import DockerResource, GlobalCacheItem, OllamaModel, ScanResult
from devsweep.risk import (
    classify_docker_risk,
    classify_global_cache_risk,
    classify_ollama_risk,
    classify_risk,
)
from devsweep.utils import format_age, format_size

_SORT_MODES: tuple[str, ...] = ("size", "age", "path")
_UNIVERSAL_TABS: tuple[tuple[str, str], ...] = (
    ("projects", "1: Projects"),
    ("global", "2: Global & AI"),
    ("docker", "3: Docker"),
    ("ollama", "4: Ollama LLMs"),
)


@dataclass
class TuiState:
    """Pure, testable state machine for the interactive project keyboard TUI."""

    all_items: list[ScanResult]
    base_path: Path | None = None
    sort_by: str = "size"
    use_trash: bool = True
    cursor: int = 0
    selected_paths: set[Path] = field(default_factory=set)
    filter_query: str = ""
    filtering: bool = False
    show_inspector: bool = False
    show_help: bool = False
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

        if key == "?":
            self.show_help = not self.show_help
            return True
        if key == "i":
            self.show_inspector = not self.show_inspector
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
        if key == "ESC" and self.filter_query:
            self.filter_query = ""
            return True
        if key in {"q", "ESC", "CTRL_C"}:
            self.cancelled = True
            return False
        return True


def _build_help_panel() -> Panel:
    help_text = Text.assemble(
        ("Navigation: ", "bold cyan"),
        ("↑/↓ or j/k move   |   Tab / 1-4 switch tabs (Universal TUI)\n", ""),
        ("Selection:  ", "bold cyan"),
        ("Space toggle   |   a all   |   o stale (>30d)   |   n none\n", ""),
        ("Controls:   ", "bold cyan"),
        ("s sort   |   t reversible/permanent   |   / filter   |   i inspector   |   ? help\n", ""),
        ("Confirm:    ", "bold cyan"),
        ("Enter / d confirm cleanup   |   q / Esc quit safely", ""),
    )
    return Panel(help_text, title="Keyboard Shortcuts", border_style="yellow", box=box.ROUNDED, expand=False)


def render_tui(state: TuiState) -> Group:
    """Render the current TUI state as a Rich Group for Live display."""
    visible = state.visible_items
    state.clamp_cursor()
    total_visible = len(visible)

    half = state.page_size // 2
    start = max(0, state.cursor - half)
    end = min(total_visible, start + state.page_size)
    if end - start < state.page_size:
        start = max(0, end - state.page_size)
    window = visible[start:end]

    mode_text = (
        Text("REVERSIBLE", style="bold green")
        if state.use_trash
        else Text("PERMANENT DELETE", style="bold red")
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

    renderables: list[object] = [
        Panel(header, border_style="cyan", box=box.ROUNDED, expand=False),
        table,
    ]

    if state.show_inspector and visible:
        cur = visible[state.cursor]
        assessment = classify_risk(cur)
        activity_label = f"IN USE ({cur.in_use_reason})" if cur.in_use else "Idle"
        info = Text.assemble(
            ("Path: ", "bold"),
            (f"{cur.path}\n", "white"),
            ("Type: ", "bold"),
            (f"{_format_folder_type(cur.folder_type)}   |   ", "cyan"),
            ("Classification: ", "bold"),
            (f"{assessment.level.value.upper()}", RISK_STYLES[assessment.level]),
            ("   |   Activity: ", "dim"),
            (activity_label, "bold red" if cur.in_use else "green"),
            ("\nReason: ", "bold"),
            (f"{assessment.reason}\n", "white"),
            ("Recommended: ", "bold"),
            (f"{assessment.recommended_action}   |   ", "cyan"),
            ("Marker verified: ", "bold"),
            ("Yes" if cur.marker_verified else "No", "green" if cur.marker_verified else "yellow"),
            ("   |   Last active: ", "dim"),
            (cur.activity_time.strftime("%Y-%m-%d %H:%M UTC"), "white"),
        )
        renderables.append(
            Panel(info, title="Artifact Inspector (i)", border_style="blue", box=box.ROUNDED, expand=False)
        )

    if state.show_help:
        renderables.append(_build_help_panel())

    footer_stats = Text.assemble(
        ("Selected: ", "bold"),
        (f"{len(state.selected_paths)}/{len(state.all_items)}", "bold cyan"),
        ("   |   Reclaimable: ", "dim"),
        (format_size(state.selected_bytes), "bold green"),
        (f"   |   Showing {len(window)}/{total_visible}", "dim"),
    )
    controls = Text(
        "Keys: ↑/↓ move | Space toggle | a all | o stale | n none | s sort | t reversible/permanent | / filter | i info | ? help | Enter ok | q quit",
        style="dim",
    )
    renderables.extend([footer_stats, controls])
    return Group(*renderables)  # type: ignore[arg-type]


# ---- Multi-Tab Universal TUI (`devsweep tui --all`) ----


@dataclass
class UniversalTuiState:
    """4-tab interactive TUI state spanning Projects, Global/AI, Docker, and Ollama."""

    project_items: list[ScanResult] = field(default_factory=list)
    global_items: list[GlobalCacheItem] = field(default_factory=list)
    docker_items: list[DockerResource] = field(default_factory=list)
    ollama_items: list[OllamaModel] = field(default_factory=list)
    base_path: Path | None = None
    active_tab: int = 0
    use_trash: bool = True
    cursors: list[int] = field(default_factory=lambda: [0, 0, 0, 0])
    selected_projects: set[Path] = field(default_factory=set)
    selected_globals: set[str] = field(default_factory=set)
    selected_docker: set[str] = field(default_factory=set)
    selected_ollama: set[str] = field(default_factory=set)
    filter_query: str = ""
    filtering: bool = False
    show_inspector: bool = False
    show_help: bool = False
    confirmed: bool = False
    cancelled: bool = False
    page_size: int = 12

    def _current_rows(self) -> list[tuple[str, str, str, int, bool, str]]:
        """Return (key, label, category_or_type, size_bytes, selected, detail) for active tab."""
        q = self.filter_query.strip().lower()
        rows: list[tuple[str, str, str, int, bool, str]] = []
        if self.active_tab == 0:
            for item in sort_scan_results(self.project_items):
                disp = _format_display_path(item.path, self.base_path)
                ftype = _format_folder_type(item.folder_type)
                if q and q not in disp.lower() and q not in ftype.lower():
                    continue
                rows.append(
                    (
                        str(item.path),
                        disp,
                        ftype,
                        item.size_bytes,
                        item.path in self.selected_projects,
                        f"Path: {item.path}\nClassification: {classify_risk(item).level.value.upper()} — {classify_risk(item).reason}\nRecommended: {classify_risk(item).recommended_action}",
                    )
                )
        elif self.active_tab == 1:
            for gc in self.global_items:
                if q and q not in gc.name.lower() and q not in gc.category.value.lower():
                    continue
                gc_risk = classify_global_cache_risk(gc)
                rows.append(
                    (
                        gc.cache_id,
                        gc.name,
                        gc.category.value,
                        gc.size_bytes,
                        gc.cache_id in self.selected_globals,
                        f"Path: {gc.path} — {gc.description}\nClassification: {gc_risk.level.value.upper()} — {gc_risk.reason}\nRecommended: {gc_risk.recommended_action}",
                    )
                )
        elif self.active_tab == 2:
            for dr in self.docker_items:
                if q and q not in dr.name.lower() and q not in dr.resource_type.value.lower():
                    continue
                dr_risk = classify_docker_risk(dr)
                rows.append(
                    (
                        dr.resource_id,
                        dr.name,
                        dr.resource_type.value,
                        dr.size_bytes,
                        dr.resource_id in self.selected_docker,
                        f"ID: {dr.resource_id} ({dr.status})\nClassification: {dr_risk.level.value.upper()} — {dr_risk.reason}\nRecommended: {dr_risk.recommended_action}",
                    )
                )
        else:
            for om in self.ollama_items:
                if q and q not in om.name.lower():
                    continue
                om_risk = classify_ollama_risk(om)
                rows.append(
                    (
                        om.name,
                        om.name,
                        "ollama",
                        om.size_bytes,
                        om.name in self.selected_ollama,
                        f"Model ID: {om.model_id} | Modified: {om.modified} | Clean via `ollama rm`\nClassification: {om_risk.level.value.upper()} — {om_risk.reason}\nRecommended: {om_risk.recommended_action}",
                    )
                )
        return rows

    @property
    def total_selected_count(self) -> int:
        return (
            len(self.selected_projects)
            + len(self.selected_globals)
            + len(self.selected_docker)
            + len(self.selected_ollama)
        )

    @property
    def total_selected_bytes(self) -> int:
        p = sum(i.size_bytes for i in self.project_items if i.path in self.selected_projects)
        g = sum(i.size_bytes for i in self.global_items if i.cache_id in self.selected_globals)
        d = sum(i.size_bytes for i in self.docker_items if i.resource_id in self.selected_docker)
        o = sum(i.size_bytes for i in self.ollama_items if i.name in self.selected_ollama)
        return p + g + d + o

    def handle_key(self, key: str) -> bool:
        """Process one normalized keypress for the 4-tab Universal TUI."""
        if self.filtering:
            if key in {"ENTER", "ESC"}:
                self.filtering = False
                return True
            if key == "BACKSPACE":
                self.filter_query = self.filter_query[:-1]
                return True
            if len(key) == 1 and key.isprintable():
                self.filter_query += key
            return True

        if key == "?":
            self.show_help = not self.show_help
            return True
        if key == "i":
            self.show_inspector = not self.show_inspector
            return True
        if key == "TAB":
            self.active_tab = (self.active_tab + 1) % 4
            return True
        if key in {"1", "2", "3", "4"}:
            self.active_tab = int(key) - 1
            return True
        if key == "t":
            self.use_trash = not self.use_trash
            return True
        if key == "/":
            self.filtering = True
            return True

        rows = self._current_rows()
        cur = self.cursors[self.active_tab]
        if rows:
            cur = max(0, min(cur, len(rows) - 1))
        else:
            cur = 0
        self.cursors[self.active_tab] = cur

        if key in {"UP", "k"}:
            if rows:
                self.cursors[self.active_tab] = (cur - 1) % len(rows)
            return True
        if key in {"DOWN", "j"}:
            if rows:
                self.cursors[self.active_tab] = (cur + 1) % len(rows)
            return True
        if key == "SPACE" and rows:
            row_key = rows[cur][0]
            if self.active_tab == 0:
                p = Path(row_key)
                self.selected_projects.symmetric_difference_update({p})
            elif self.active_tab == 1:
                self.selected_globals.symmetric_difference_update({row_key})
            elif self.active_tab == 2:
                self.selected_docker.symmetric_difference_update({row_key})
            else:
                self.selected_ollama.symmetric_difference_update({row_key})
            return True
        if key == "a":
            if self.active_tab == 0:
                self.selected_projects.update(Path(r[0]) for r in rows)
            elif self.active_tab == 1:
                self.selected_globals.update(r[0] for r in rows)
            elif self.active_tab == 2:
                self.selected_docker.update(r[0] for r in rows)
            else:
                self.selected_ollama.update(r[0] for r in rows)
            return True
        if key == "n":
            if self.active_tab == 0:
                self.selected_projects.clear()
            elif self.active_tab == 1:
                self.selected_globals.clear()
            elif self.active_tab == 2:
                self.selected_docker.clear()
            else:
                self.selected_ollama.clear()
            return True
        if key in {"ENTER", "d"}:
            self.confirmed = True
            return False
        if key == "ESC" and self.filter_query:
            self.filter_query = ""
            return True
        if key in {"q", "ESC", "CTRL_C"}:
            self.cancelled = True
            return False
        return True


def render_universal_tui(state: UniversalTuiState) -> Group:
    """Render the 4-tab Universal TUI."""
    tab_bar = Text()
    counts = [
        len(state.project_items),
        len(state.global_items),
        len(state.docker_items),
        len(state.ollama_items),
    ]
    for idx, (_, title) in enumerate(_UNIVERSAL_TABS):
        style = "bold black on cyan" if idx == state.active_tab else "dim"
        tab_bar.append(f" {title} ({counts[idx]}) ", style=style)
        if idx < 3:
            tab_bar.append("  ")

    mode_str = "REVERSIBLE" if state.use_trash else "PERMANENT"
    tab_bar.append(f"   |   Mode: {mode_str}", style="bold green" if state.use_trash else "bold red")

    rows = state._current_rows()
    cur = min(state.cursors[state.active_tab], max(0, len(rows) - 1)) if rows else 0
    state.cursors[state.active_tab] = cur

    half = state.page_size // 2
    start = max(0, cur - half)
    end = min(len(rows), start + state.page_size)
    window = rows[start:end]

    table = Table(box=box.ROUNDED, header_style="bold white", border_style="bright_black", expand=False)
    table.add_column("", width=2, no_wrap=True)
    table.add_column("Sel", justify="center", no_wrap=True)
    table.add_column("Item", style="white", overflow="fold")
    table.add_column("Type", style="cyan", no_wrap=True)
    table.add_column("Size", justify="right", style="bold green", no_wrap=True)

    for offset, (_, label, rtype, size_b, is_sel, _) in enumerate(window):
        idx = start + offset
        is_cur = idx == cur
        table.add_row(
            Text(">", style="bold cyan") if is_cur else Text(" "),
            Text("[x]", style="bold green") if is_sel else Text("[ ]", style="dim"),
            Text(label, style="bold white" if is_cur else "white"),
            Text(rtype),
            Text(format_size(size_b), style="bold green"),
            style="on grey15" if is_cur else "",
        )
    if not window:
        table.add_row("", "", Text("(No items in this tab)", style="dim"), "", "")

    renderables: list[object] = [
        Panel(tab_bar, title="DevSweep Universal TUI", border_style="cyan", box=box.ROUNDED, expand=False),
        table,
    ]
    if state.show_inspector and rows:
        renderables.append(
            Panel(Text(rows[cur][5]), title="Inspector (i)", border_style="blue", box=box.ROUNDED, expand=False)
        )
    if state.show_help:
        renderables.append(_build_help_panel())

    footer = Text.assemble(
        ("Total selected (all tabs): ", "bold"),
        (f"{state.total_selected_count} item(s)", "bold cyan"),
        ("   |   Reclaimable: ", "dim"),
        (format_size(state.total_selected_bytes), "bold green"),
    )
    controls = Text(
        "Keys: Tab/1-4 switch tabs | ↑/↓ move | Space toggle | a all | n none | t reversible/permanent | / filter | i info | ? help | Enter ok | q quit",
        style="dim",
    )
    renderables.extend([footer, controls])
    return Group(*renderables)  # type: ignore[arg-type]


def read_key() -> str:
    """Read a normalized keypress across Windows, macOS, and Linux."""
    if sys.platform == "win32":
        import msvcrt

        ch = msvcrt.getwch()
        if ch == "\x03":
            return "CTRL_C"
        if ch == "\x1b":
            return "ESC"
        if ch == "\t":
            return "TAB"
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
        if ch == "\t":
            return "TAB"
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
    """Run the single-tab project keyboard TUI selector and return (selected_items, use_trash)."""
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


def run_universal_tui(
    *,
    project_items: Sequence[ScanResult],
    global_items: Sequence[GlobalCacheItem],
    docker_items: Sequence[DockerResource],
    ollama_items: Sequence[OllamaModel],
    console: Console | None = None,
    base_path: Path | None = None,
    use_trash: bool = True,
) -> tuple[
    list[ScanResult],
    list[GlobalCacheItem],
    list[DockerResource],
    list[OllamaModel],
    bool,
]:
    """Run the 4-tab Universal TUI and return selected items across all categories + use_trash."""
    active_console = console or get_console()
    state = UniversalTuiState(
        project_items=list(project_items),
        global_items=list(global_items),
        docker_items=list(docker_items),
        ollama_items=list(ollama_items),
        base_path=base_path,
        use_trash=use_trash,
    )
    if not (state.project_items or state.global_items or state.docker_items or state.ollama_items):
        return [], [], [], [], use_trash

    with Live(
        render_universal_tui(state),
        console=active_console,
        refresh_per_second=12,
        transient=True,
    ) as live:
        while True:
            key = read_key()
            keep_running = state.handle_key(key)
            live.update(render_universal_tui(state))
            if not keep_running:
                break

    if state.cancelled or not state.confirmed:
        return [], [], [], [], state.use_trash

    sel_proj = [i for i in state.project_items if i.path in state.selected_projects]
    sel_glob = [i for i in state.global_items if i.cache_id in state.selected_globals]
    sel_dock = [i for i in state.docker_items if i.resource_id in state.selected_docker]
    sel_olla = [i for i in state.ollama_items if i.name in state.selected_ollama]
    return sel_proj, sel_glob, sel_dock, sel_olla, state.use_trash
