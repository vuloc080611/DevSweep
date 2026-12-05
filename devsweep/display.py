"""Rich terminal UI formatting, tables, progress indicators, and prompts."""

import json
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from rich import box
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.progress import BarColumn, MofNCompleteColumn, Progress, SpinnerColumn, TextColumn
from rich.prompt import Confirm, Prompt
from rich.table import Table
from rich.text import Text

from devsweep.models import (
    DeleteResult,
    DockerCleanResult,
    DockerResource,
    DockerResourceType,
    FolderType,
    ScanResult,
)
from devsweep.utils import format_size

FOLDER_TYPE_STYLES: dict[FolderType, str] = {
    FolderType.NODE_MODULES: "bold yellow",
    FolderType.VENV: "bold cyan",
    FolderType.RUST_TARGET: "bold red",
    FolderType.DIST: "bold magenta",
    FolderType.BUILD: "bold blue",
    FolderType.PYCACHE: "green",
    FolderType.NEXT: "bright_cyan",
    FolderType.NUXT: "bright_green",
    FolderType.COVERAGE: "bright_magenta",
    FolderType.PYTEST_CACHE: "bright_blue",
    FolderType.GRADLE: "bold green",
    FolderType.TURBO: "bright_red",
    FolderType.PARCEL_CACHE: "bright_yellow",
    FolderType.MYPY_CACHE: "cyan",
    FolderType.RUFF_CACHE: "magenta",
    FolderType.DIRECTORY: "white",
    FolderType.OTHER: "white",
}

DOCKER_TYPE_STYLES: dict[DockerResourceType, str] = {
    DockerResourceType.IMAGE: "bold yellow",
    DockerResourceType.CONTAINER: "bold cyan",
    DockerResourceType.VOLUME: "bold magenta",
    DockerResourceType.BUILD_CACHE: "bold blue",
}

_UTF_ICONS: dict[str, str] = {
    "sweep": "🧹",
    "scan": "🔍",
    "docker": "🐳",
    "ok": "✅",
    "warn": "⚠️",
    "error": "❌",
    "dry_run": "🧪",
    "sparkle": "✨",
    "home": "🏠",
}

_ASCII_ICONS: dict[str, str] = {
    "sweep": "*",
    "scan": ">",
    "docker": "[Docker]",
    "ok": "[OK]",
    "warn": "[!]",
    "error": "[ERR]",
    "dry_run": "[DRY RUN]",
    "sparkle": "[OK]",
    "home": "[HOME]",
}


def get_console(no_color: bool = False) -> Console:
    """Create a configured Rich Console respecting the no_color preference."""
    if no_color:
        return Console(
            no_color=True,
            color_system=None,
            force_terminal=False,
            highlight=False,
        )
    return Console(no_color=False, highlight=False)


def _supports_unicode_icons(console: Console) -> bool:
    encoding = (console.encoding or "").lower()
    return encoding.startswith("utf") and not console.no_color


def get_icon(name: str, console: Console) -> str:
    """Return a consistent Unicode icon when supported, or a clean ASCII fallback."""
    table = _UTF_ICONS if _supports_unicode_icons(console) else _ASCII_ICONS
    return table.get(name, "")


def get_folder_style(folder_type: FolderType | str) -> str:
    """Return the Rich style string associated with a folder type."""
    if isinstance(folder_type, FolderType):
        return FOLDER_TYPE_STYLES.get(folder_type, "white")
    try:
        return FOLDER_TYPE_STYLES.get(FolderType(folder_type), "white")
    except ValueError:
        return "white"


def _format_folder_type(folder_type: FolderType | str) -> str:
    return folder_type.value if isinstance(folder_type, FolderType) else str(folder_type)


def _format_display_path(item_path: Path, base_path: Path | None) -> str:
    if base_path is None:
        return str(item_path)
    try:
        return str(item_path.relative_to(base_path))
    except ValueError:
        return str(item_path)


def sort_scan_results(results: Sequence[ScanResult]) -> list[ScanResult]:
    """Return scan results sorted by descending byte size, then path."""
    return sorted(results, key=lambda item: (-item.size_bytes, str(item.path)))


@contextmanager
def scanning_spinner(
    console: Console,
    message: str = "Scanning directories...",
) -> Iterator[None]:
    """Display a transient Rich spinner while scanning is in progress."""
    spinner_name = "dots" if _supports_unicode_icons(console) else "line"

    with Progress(
        SpinnerColumn(spinner_name=spinner_name, style="cyan"),
        TextColumn("[bold cyan]{task.description}[/bold cyan]"),
        transient=True,
        console=console,
    ) as progress:
        progress.add_task(description=message, total=None)
        yield


@contextmanager
def multi_path_scan_progress(
    total_roots: int,
    console: Console,
) -> Iterator[Callable[[Path, int, int], None]]:
    """Display an overall Rich progress bar when scanning multiple target roots."""
    spinner_name = "dots" if _supports_unicode_icons(console) else "line"

    with Progress(
        SpinnerColumn(spinner_name=spinner_name, style="cyan"),
        TextColumn("[bold cyan]{task.description}[/bold cyan]"),
        BarColumn(),
        MofNCompleteColumn(),
        transient=True,
        console=console,
    ) as progress:
        task_id = progress.add_task("Scanning directories...", total=max(total_roots, 1))

        def _on_root(root: Path, index: int, total: int) -> None:
            safe_label = escape(root.name or str(root))
            progress.update(
                task_id,
                completed=index - 1,
                description=f"Scanning {safe_label} ({index}/{total})...",
            )

        yield _on_root
        progress.update(task_id, completed=max(total_roots, 1))


def build_scan_table(
    results: Sequence[ScanResult],
    base_path: Path | None = None,
    show_index: bool = False,
) -> Table:
    """Build a Rich Table presenting scanned folders sorted largest-first."""
    table = Table(
        title="Cleanable Developer Folders",
        box=box.ROUNDED,
        header_style="bold white",
        border_style="bright_black",
        show_lines=False,
        expand=False,
    )
    if show_index:
        table.add_column("#", justify="right", style="dim", no_wrap=True)
    table.add_column("Path", style="white", overflow="fold")
    table.add_column("Type", no_wrap=True)
    table.add_column("Size", justify="right", style="bold green", no_wrap=True)

    sorted_items = sort_scan_results(results)
    for idx, item in enumerate(sorted_items, start=1):
        type_label = _format_folder_type(item.folder_type)
        type_style = get_folder_style(item.folder_type)
        display_path = _format_display_path(item.path, base_path)

        row: list[Text | str] = []
        if show_index:
            row.append(str(idx))
        row.append(Text(display_path))
        row.append(Text(type_label, style=type_style))
        row.append(Text(format_size(item.size_bytes), style="bold green"))
        table.add_row(*row)

    return table


def _format_targets_summary(
    summary_text: Text,
    base_path: Path | None = None,
    base_paths: Sequence[Path] | None = None,
) -> None:
    targets: list[Path] = list(base_paths) if base_paths is not None else (
        [base_path] if base_path is not None else []
    )
    if not targets:
        return
    if len(targets) == 1:
        summary_text.append("Target: ", style="bold")
        summary_text.append(f"{targets[0]}\n", style="dim")
        return

    preview = ", ".join(str(p) for p in targets[:3])
    if len(targets) > 3:
        preview = f"{preview} (+{len(targets) - 3} more)"
    summary_text.append(f"Targets ({len(targets)}): ", style="bold")
    summary_text.append(f"{preview}\n", style="dim")


def build_summary_panel(
    results: Sequence[ScanResult],
    base_path: Path | None = None,
    title: str = "Scan Summary",
    base_paths: Sequence[Path] | None = None,
) -> Panel:
    """Build a summary Rich Panel showing total reclaimable disk space."""
    total_size = sum(item.size_bytes for item in results)
    summary_text = Text()
    _format_targets_summary(summary_text, base_path=base_path, base_paths=base_paths)

    summary_text.append("Folders found: ", style="bold")
    summary_text.append(f"{len(results)}", style="bold cyan")
    summary_text.append("   |   ", style="dim")
    summary_text.append("Total reclaimable: ", style="bold")
    summary_text.append(format_size(total_size), style="bold green")

    return Panel(
        summary_text,
        title=title,
        border_style="cyan",
        box=box.ROUNDED,
        expand=False,
    )


def show_dry_run_banner(console: Console | None = None) -> None:
    """Display a prominent warning banner for dry-run mode."""
    active_console = console or get_console()
    prefix = get_icon("dry_run", active_console)
    base_label = "DRY RUN - No files will be deleted"
    label = f"{prefix} {base_label}" if _supports_unicode_icons(active_console) else base_label
    banner_text = Text(label, style="bold yellow")
    active_console.print(
        Panel(
            banner_text,
            border_style="yellow",
            box=box.ROUNDED,
            expand=False,
        )
    )


def show_smart_home_notice(
    roots: Sequence[Path],
    used_common_dirs: bool,
    console: Console | None = None,
) -> None:
    """Inform the user which project folders are scanned during `devsweep scan ~`."""
    active_console = console or get_console()
    prefix = get_icon("home", active_console)
    if used_common_dirs:
        names = ", ".join(p.name for p in roots)
        notice = Text.assemble(
            (f"{prefix} Smart home scan: ", "bold cyan"),
            (f"scanning {len(roots)} project folder(s) ({names})", "dim"),
        )
    else:
        notice = Text.assemble(
            (f"{prefix} Smart home scan: ", "bold cyan"),
            ("scanning home directory (skipping heavy OS folders)", "dim"),
        )
    active_console.print(notice)


def show_scan_results(
    results: list[ScanResult],
    console: Console | None = None,
    base_path: Path | None = None,
    show_index: bool = False,
    base_paths: Sequence[Path] | None = None,
) -> None:
    """Render scan results as a styled Rich table and summary panel."""
    active_console = console or get_console()
    effective_base = (
        base_path
        if base_path is not None
        else (base_paths[0] if base_paths is not None and len(base_paths) == 1 else None)
    )

    if not results:
        sparkle = get_icon("sparkle", active_console)
        empty_text = Text()
        _format_targets_summary(empty_text, base_path=base_path, base_paths=base_paths)
        empty_text.append(
            f"{sparkle} Workspace is clean! "
            "No cleanable folders found (0 folders, 0 B reclaimable).",
            style="green",
        )
        active_console.print(
            Panel(
                empty_text,
                title="Scan Summary",
                border_style="green",
                box=box.ROUNDED,
                expand=False,
            )
        )
        return

    table = build_scan_table(results, base_path=effective_base, show_index=show_index)
    panel = build_summary_panel(results, base_path=effective_base, base_paths=base_paths)
    active_console.print(table)
    active_console.print(panel)


def build_selection_table(
    items: Sequence[ScanResult],
    selected_indices: set[int],
    base_path: Path | None = None,
) -> Table:
    """Build an interactive checkbox table using 1-based item indices."""
    table = Table(
        title="Select Folders to Clean",
        box=box.ROUNDED,
        header_style="bold white",
        border_style="bright_black",
        expand=False,
    )
    table.add_column("#", justify="right", style="dim", no_wrap=True)
    table.add_column("Selected", justify="center", no_wrap=True)
    table.add_column("Path", style="white", overflow="fold")
    table.add_column("Type", no_wrap=True)
    table.add_column("Size", justify="right", style="bold green", no_wrap=True)

    for idx, item in enumerate(items, start=1):
        is_selected = idx in selected_indices
        marker = Text("[x]", style="bold green") if is_selected else Text("[ ]", style="dim")
        type_label = _format_folder_type(item.folder_type)
        type_style = get_folder_style(item.folder_type)
        display_path = _format_display_path(item.path, base_path)

        table.add_row(
            str(idx),
            marker,
            Text(display_path),
            Text(type_label, style=type_style),
            Text(format_size(item.size_bytes), style="bold green"),
        )

    return table


def parse_index_tokens(raw_input: str, total_items: int) -> set[int]:
    """Parse 1-based numbers and ranges (e.g. '1, 3-5') into a set of indices."""
    if total_items < 1:
        raise ValueError("No items available to select.")

    tokens = [tok for tok in raw_input.replace(",", " ").split() if tok]
    if not tokens:
        return set()

    indices: set[int] = set()
    for token in tokens:
        if "-" in token:
            parts = token.split("-", maxsplit=1)
            if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
                raise ValueError(f"Invalid range '{token}'.")
            start, end = int(parts[0]), int(parts[1])
            if start < 1 or end > total_items or start > end:
                raise ValueError(f"Range '{token}' is out of bounds (1-{total_items}).")
            indices.update(range(start, end + 1))
        elif token.isdigit():
            idx = int(token)
            if idx < 1 or idx > total_items:
                raise ValueError(f"Index '{idx}' is out of bounds (1-{total_items}).")
            indices.add(idx)
        else:
            raise ValueError(f"Unknown selection '{token}'.")
    return indices


def select_folders_interactive(
    results: Sequence[ScanResult],
    console: Console | None = None,
    base_path: Path | None = None,
) -> list[ScanResult]:
    """Prompt the user to interactively select folders with Select All / Select None."""
    active_console = console or get_console()
    ordered_items = sort_scan_results(results)
    if not ordered_items:
        return []

    total = len(ordered_items)
    selected_indices: set[int] = set()

    while True:
        active_console.print(
            build_selection_table(ordered_items, selected_indices, base_path=base_path)
        )
        selected_bytes = sum(ordered_items[idx - 1].size_bytes for idx in selected_indices)
        active_console.print(
            Text.assemble(
                ("Selected: ", "bold"),
                (f"{len(selected_indices)}/{total}", "bold cyan"),
                ("   |   ", "dim"),
                ("Size: ", "bold"),
                (format_size(selected_bytes), "bold green"),
            )
        )
        active_console.print(
            Text(
                "Commands: numbers/ranges (e.g. 1,3-5) to toggle | "
                "'all' (Select All) | 'none' (Select None) | 'done' (or Enter) | 'q' (Cancel)",
                style="dim",
            )
        )

        try:
            choice = Prompt.ask("Selection", console=active_console, default="done").strip()
        except (EOFError, KeyboardInterrupt):
            return []

        lowered = choice.lower()
        if lowered in {"", "done", "d", "ok"}:
            break
        if lowered in {"q", "quit", "cancel"}:
            return []
        if lowered in {"all", "a"}:
            selected_indices = set(range(1, total + 1))
            continue
        if lowered in {"none", "n"}:
            selected_indices.clear()
            continue

        try:
            toggled = parse_index_tokens(choice, total)
        except ValueError as exc:
            show_error(str(exc), console=active_console)
            continue

        selected_indices.symmetric_difference_update(toggled)

    return [ordered_items[idx - 1] for idx in sorted(selected_indices)]


def confirm_deletion(
    selected: Sequence[ScanResult],
    console: Console | None = None,
) -> bool:
    """Prompt user for explicit confirmation before deleting selected folders."""
    active_console = console or get_console()
    total_size = sum(item.size_bytes for item in selected)
    prompt_text = Text.assemble(
        ("Are you sure you want to delete ", "bold yellow"),
        (f"{len(selected)}", "bold red"),
        (" folder(s) (", "bold yellow"),
        (format_size(total_size), "bold red"),
        (")?", "bold yellow"),
    )
    active_console.print(prompt_text)

    try:
        return Confirm.ask("Confirm deletion", console=active_console, default=False)
    except (EOFError, KeyboardInterrupt):
        return False


@contextmanager
def deletion_progress(
    total: int,
    console: Console,
) -> Iterator[Callable[[Path, int, int], None]]:
    """Display a Rich progress bar during folder deletion and yield a callback."""
    encoding = (console.encoding or "").lower()
    spinner_name = "dots" if encoding.startswith("utf") and not console.no_color else "line"

    with Progress(
        SpinnerColumn(spinner_name=spinner_name, style="yellow"),
        TextColumn("[bold yellow]{task.description}[/bold yellow]"),
        BarColumn(),
        MofNCompleteColumn(),
        transient=True,
        console=console,
    ) as progress:
        task_id = progress.add_task("Deleting folders...", total=max(total, 1))

        def _on_progress(current_path: Path, index: int, total_items: int) -> None:
            safe_name = escape(current_path.name or str(current_path))
            progress.update(
                task_id,
                completed=index - 1,
                description=f"Deleting {safe_name} ({index}/{total_items})...",
            )

        yield _on_progress
        progress.update(task_id, completed=max(total, 1))


def show_delete_summary(
    result: DeleteResult,
    console: Console | None = None,
    base_path: Path | None = None,
) -> None:
    """Display a detailed summary report after folder deletion completes."""
    active_console = console or get_console()
    summary_text = Text()
    summary_text.append("Deleted: ", style="bold")
    summary_text.append(f"{result.deleted_count} folder(s)\n", style="bold cyan")
    summary_text.append("Freed space: ", style="bold")
    summary_text.append(f"{format_size(result.freed_bytes)}\n", style="bold green")
    summary_text.append("Errors: ", style="bold")
    summary_text.append(
        str(result.failed_count),
        style="bold red" if result.failed_count > 0 else "bold green",
    )
    if result.skipped_count > 0:
        summary_text.append("   |   ", style="dim")
        summary_text.append("Skipped: ", style="bold")
        summary_text.append(str(result.skipped_count), style="bold yellow")

    if result.failed_count > 0:
        border_style = "red"
    elif result.skipped_count > 0:
        border_style = "yellow"
    else:
        border_style = "green"

    active_console.print(
        Panel(
            summary_text,
            title="Cleanup Summary",
            border_style=border_style,
            box=box.ROUNDED,
            expand=False,
        )
    )

    for failed_path, reason in result.failed:
        display_path = _format_display_path(failed_path, base_path)
        err_line = Text("  [Failed] ", style="bold red")
        err_line.append(f"{display_path}: {reason}")
        active_console.print(err_line)

    for skipped_path, reason in result.skipped:
        display_path = _format_display_path(skipped_path, base_path)
        skip_line = Text("  [Skipped] ", style="bold yellow")
        skip_line.append(f"{display_path}: {reason}")
        active_console.print(skip_line)


def get_docker_style(resource_type: DockerResourceType | str) -> str:
    """Return the Rich style string associated with a Docker resource type."""
    if isinstance(resource_type, DockerResourceType):
        return DOCKER_TYPE_STYLES.get(resource_type, "white")
    try:
        return DOCKER_TYPE_STYLES.get(DockerResourceType(resource_type), "white")
    except ValueError:
        return "white"


def build_docker_table(
    resources: Sequence[DockerResource],
    selected_indices: set[int] | None = None,
) -> Table:
    """Build a Rich Table displaying unused Docker resources."""
    is_selectable = selected_indices is not None
    table = Table(
        title="Select Docker Resources to Clean" if is_selectable else "Unused Docker Resources",
        box=box.ROUNDED,
        header_style="bold white",
        border_style="bright_black",
        expand=False,
    )
    if is_selectable:
        table.add_column("#", justify="right", style="dim", no_wrap=True)
        table.add_column("Selected", justify="center", no_wrap=True)
    table.add_column("Resource", style="white", overflow="fold")
    table.add_column("Type", no_wrap=True)
    table.add_column("Status", style="dim", overflow="fold")
    table.add_column("Size", justify="right", style="bold green", no_wrap=True)

    for idx, item in enumerate(resources, start=1):
        row: list[Text | str] = []
        if is_selectable and selected_indices is not None:
            row.append(str(idx))
            row.append(
                Text("[x]", style="bold green")
                if idx in selected_indices
                else Text("[ ]", style="dim")
            )
        row.append(Text(item.name))
        row.append(Text(item.resource_type.value, style=get_docker_style(item.resource_type)))
        row.append(Text(item.status or "-"))
        row.append(Text(format_size(item.size_bytes), style="bold green"))
        table.add_row(*row)

    return table


def build_docker_summary_panel(
    resources: Sequence[DockerResource],
    title: str = "Docker Scan Summary",
) -> Panel:
    """Build a summary Rich Panel showing reclaimable Docker space."""
    total_size = sum(item.size_bytes for item in resources)
    summary_text = Text()
    summary_text.append("Resources found: ", style="bold")
    summary_text.append(f"{len(resources)}", style="bold cyan")
    summary_text.append("   |   ", style="dim")
    summary_text.append("Total reclaimable: ", style="bold")
    summary_text.append(format_size(total_size), style="bold green")

    return Panel(
        summary_text,
        title=title,
        border_style="cyan",
        box=box.ROUNDED,
        expand=False,
    )


def show_docker_results(
    resources: Sequence[DockerResource],
    console: Console | None = None,
) -> None:
    """Render unused Docker resources in a Rich table and summary panel."""
    active_console = console or get_console()
    if not resources:
        active_console.print(
            Panel(
                Text(
                    "Docker looks clean! No unused Docker resources found "
                    "(0 items, 0 B reclaimable).",
                    style="green",
                ),
                title="Docker Scan Summary",
                border_style="green",
                box=box.ROUNDED,
                expand=False,
            )
        )
        return

    active_console.print(build_docker_table(resources))
    active_console.print(build_docker_summary_panel(resources))


def select_docker_interactive(
    resources: Sequence[DockerResource],
    console: Console | None = None,
) -> list[DockerResource]:
    """Prompt the user to interactively select Docker resources to clean."""
    active_console = console or get_console()
    ordered = list(resources)
    if not ordered:
        return []

    total = len(ordered)
    selected_indices: set[int] = set()

    while True:
        active_console.print(build_docker_table(ordered, selected_indices=selected_indices))
        selected_bytes = sum(ordered[idx - 1].size_bytes for idx in selected_indices)
        active_console.print(
            Text.assemble(
                ("Selected: ", "bold"),
                (f"{len(selected_indices)}/{total}", "bold cyan"),
                ("   |   ", "dim"),
                ("Size: ", "bold"),
                (format_size(selected_bytes), "bold green"),
            )
        )
        active_console.print(
            Text(
                "Commands: numbers/ranges (e.g. 1,3-5) to toggle | "
                "'all' (Select All) | 'none' (Select None) | 'done' (or Enter) | 'q' (Cancel)",
                style="dim",
            )
        )

        try:
            choice = Prompt.ask("Selection", console=active_console, default="done").strip()
        except (EOFError, KeyboardInterrupt):
            return []

        lowered = choice.lower()
        if lowered in {"", "done", "d", "ok"}:
            break
        if lowered in {"q", "quit", "cancel"}:
            return []
        if lowered in {"all", "a"}:
            selected_indices = set(range(1, total + 1))
            continue
        if lowered in {"none", "n"}:
            selected_indices.clear()
            continue

        try:
            toggled = parse_index_tokens(choice, total)
        except ValueError as exc:
            show_error(str(exc), console=active_console)
            continue

        selected_indices.symmetric_difference_update(toggled)

    return [ordered[idx - 1] for idx in sorted(selected_indices)]


def confirm_docker_deletion(
    selected: Sequence[DockerResource],
    console: Console | None = None,
) -> bool:
    """Prompt user for explicit confirmation before cleaning Docker resources."""
    active_console = console or get_console()
    total_size = sum(item.size_bytes for item in selected)
    prompt_text = Text.assemble(
        ("Are you sure you want to remove ", "bold yellow"),
        (f"{len(selected)}", "bold red"),
        (" unused Docker resource(s) (", "bold yellow"),
        (format_size(total_size), "bold red"),
        (")?", "bold yellow"),
    )
    active_console.print(prompt_text)

    try:
        return Confirm.ask("Confirm Docker cleanup", console=active_console, default=False)
    except (EOFError, KeyboardInterrupt):
        return False


@contextmanager
def docker_clean_progress(
    total: int,
    console: Console,
) -> Iterator[Callable[[DockerResource, int, int], None]]:
    """Display a Rich progress bar while removing Docker resources."""
    encoding = (console.encoding or "").lower()
    spinner_name = "dots" if encoding.startswith("utf") and not console.no_color else "line"

    with Progress(
        SpinnerColumn(spinner_name=spinner_name, style="yellow"),
        TextColumn("[bold yellow]{task.description}[/bold yellow]"),
        BarColumn(),
        MofNCompleteColumn(),
        transient=True,
        console=console,
    ) as progress:
        task_id = progress.add_task("Cleaning Docker resources...", total=max(total, 1))

        def _on_progress(resource: DockerResource, index: int, total_items: int) -> None:
            safe_name = escape(resource.name)
            progress.update(
                task_id,
                completed=index - 1,
                description=f"Removing {safe_name} ({index}/{total_items})...",
            )

        yield _on_progress
        progress.update(task_id, completed=max(total, 1))


def show_docker_clean_summary(
    result: DockerCleanResult,
    console: Console | None = None,
) -> None:
    """Display a summary report after Docker cleanup completes."""
    active_console = console or get_console()
    summary_text = Text()
    summary_text.append("Cleaned: ", style="bold")
    summary_text.append(f"{result.cleaned_count} resource(s)\n", style="bold cyan")
    summary_text.append("Reclaimed space: ", style="bold")
    summary_text.append(f"{format_size(result.reclaimed_bytes)}\n", style="bold green")
    summary_text.append("Errors: ", style="bold")
    summary_text.append(
        str(result.failed_count),
        style="bold red" if result.failed_count > 0 else "bold green",
    )
    if result.skipped_count > 0:
        summary_text.append("   |   ", style="dim")
        summary_text.append("Skipped: ", style="bold")
        summary_text.append(str(result.skipped_count), style="bold yellow")

    if result.failed_count > 0:
        border_style = "red"
    elif result.skipped_count > 0:
        border_style = "yellow"
    else:
        border_style = "green"

    active_console.print(
        Panel(
            summary_text,
            title="Docker Cleanup Summary",
            border_style=border_style,
            box=box.ROUNDED,
            expand=False,
        )
    )

    for name, reason in result.failed:
        err_line = Text("  [Failed] ", style="bold red")
        err_line.append(f"{name}: {reason}")
        active_console.print(err_line)

    for name, reason in result.skipped:
        skip_line = Text("  [Skipped] ", style="bold yellow")
        skip_line.append(f"{name}: {reason}")
        active_console.print(skip_line)


def show_error(
    message: str,
    console: Console | None = None,
    hint: str | None = None,
) -> None:
    """Render a styled Rich error panel with an optional troubleshooting hint."""
    active_console = console or get_console()
    err_icon = get_icon("error", active_console)
    body = Text("Error: ", style="bold red")
    body.append(message)
    if hint:
        body.append("\nHint: ", style="bold yellow")
        body.append(hint, style="dim")

    active_console.print(
        Panel(
            body,
            title=f"{err_icon} Error",
            border_style="red",
            box=box.ROUNDED,
            expand=False,
        )
    )


def format_scan_results_json(
    results: Sequence[ScanResult],
    targets: Sequence[Path] | None = None,
) -> str:
    """Serialize discovered folder scan results into a deterministic JSON payload."""
    ordered = sort_scan_results(results)
    total_reclaimable = sum(item.size_bytes for item in ordered)
    payload: dict[str, object] = {
        "targets": [str(target) for target in targets] if targets is not None else [],
        "count": len(ordered),
        "total_reclaimable_bytes": total_reclaimable,
        "total_reclaimable_human": format_size(total_reclaimable),
        "items": [
            {
                "path": str(item.path),
                "folder_type": _format_folder_type(item.folder_type),
                "size_bytes": item.size_bytes,
                "size_human": format_size(item.size_bytes),
                "modified_time": item.modified_time.isoformat(),
            }
            for item in ordered
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def format_docker_results_json(resources: Sequence[DockerResource]) -> str:
    """Serialize unused Docker scan results into a deterministic JSON payload."""
    ordered = list(resources)
    total_reclaimable = sum(item.size_bytes for item in ordered)
    payload: dict[str, object] = {
        "count": len(ordered),
        "total_reclaimable_bytes": total_reclaimable,
        "total_reclaimable_human": format_size(total_reclaimable),
        "resources": [
            {
                "resource_id": item.resource_id,
                "name": item.name,
                "resource_type": item.resource_type.value,
                "size_bytes": item.size_bytes,
                "size_human": format_size(item.size_bytes),
                "status": item.status,
            }
            for item in ordered
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)
