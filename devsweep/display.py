"""Rich terminal UI formatting, tables, dashboards, progress indicators, and prompts."""

import json
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from rich import box
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.progress import BarColumn, MofNCompleteColumn, Progress, SpinnerColumn, TextColumn
from rich.prompt import Confirm, Prompt
from rich.table import Table
from rich.text import Text

from devsweep.audit_history import AuditComparison, format_signed_delta
from devsweep.doctor import DoctorCheck
from devsweep.history import get_trash_restore_hint
from devsweep.hold import find_hold
from devsweep.i18n import t
from devsweep.models import (
    SCHEMA_VERSION,
    CacheCategory,
    CleanMode,
    CleanupStatus,
    DeleteResult,
    DockerCleanResult,
    DockerResource,
    DockerResourceType,
    FolderType,
    GlobalCacheItem,
    GlobalCleanResult,
    HuggingFaceRepoItem,
    OllamaModel,
    RiskLevel,
    ScanResult,
    SweepHistoryEntry,
)
from devsweep.recommend import RecommendationSummary
from devsweep.risk import (
    classify_docker_risk,
    classify_global_cache_risk,
    classify_risk,
    summarize_risk_breakdown,
)
from devsweep.utils import format_age, format_size

RISK_STYLES: dict[RiskLevel, str] = {
    RiskLevel.SAFE: "bold green",
    RiskLevel.REGENERABLE: "bold yellow",
    RiskLevel.CAUTION: "bold dark_orange",
    RiskLevel.PROTECTED: "bold red",
}

FOLDER_TYPE_STYLES: dict[FolderType, str] = {
    FolderType.NODE_MODULES: "bold yellow",
    FolderType.VENV: "bold cyan",
    FolderType.RUST_TARGET: "bold red",
    FolderType.DIST: "bold magenta",
    FolderType.BUILD: "bold blue",
    FolderType.OUT: "blue",
    FolderType.PYCACHE: "green",
    FolderType.NEXT: "bright_cyan",
    FolderType.NUXT: "bright_green",
    FolderType.SVELTE_KIT: "bright_red",
    FolderType.ASTRO: "bright_magenta",
    FolderType.VITE: "bold bright_yellow",
    FolderType.ANGULAR: "red",
    FolderType.EXPO: "bright_white",
    FolderType.COVERAGE: "bright_magenta",
    FolderType.PYTEST_CACHE: "bright_blue",
    FolderType.GRADLE: "bold green",
    FolderType.TURBO: "bright_red",
    FolderType.PARCEL_CACHE: "bright_yellow",
    FolderType.MYPY_CACHE: "cyan",
    FolderType.RUFF_CACHE: "magenta",
    FolderType.TOX: "yellow",
    FolderType.NOX: "yellow",
    FolderType.HYPOTHESIS: "cyan",
    FolderType.DART_TOOL: "bright_cyan",
    FolderType.TERRAFORM: "bold magenta",
    FolderType.DOTNET_BIN: "blue",
    FolderType.DOTNET_OBJ: "bright_blue",
    FolderType.NX: "bold bright_cyan",
    FolderType.DOCUSAURUS: "green",
    FolderType.STORYBOOK: "bright_magenta",
    FolderType.PLAYWRIGHT_REPORT: "bright_green",
    FolderType.TEST_RESULTS: "yellow",
    FolderType.ZIG_CACHE: "bold yellow",
    FolderType.ZIG_OUT: "yellow",
    FolderType.ELIXIR_BUILD: "magenta",
    FolderType.ELIXIR_DEPS: "bright_magenta",
    FolderType.HASKELL_STACK: "blue",
    FolderType.HASKELL_DIST: "bright_blue",
    FolderType.CMAKE_BUILD: "cyan",
    FolderType.PODS: "bright_red",
    FolderType.GODOT: "bright_blue",
    FolderType.CDK_OUT: "yellow",
    FolderType.AWS_SAM: "bright_yellow",
    FolderType.SERVERLESS: "red",
    FolderType.CUSTOM: "bold white",
    FolderType.DIRECTORY: "white",
    FolderType.OTHER: "white",
}

DOCKER_TYPE_STYLES: dict[DockerResourceType, str] = {
    DockerResourceType.IMAGE: "bold yellow",
    DockerResourceType.CONTAINER: "bold cyan",
    DockerResourceType.VOLUME: "bold magenta",
    DockerResourceType.BUILD_CACHE: "bold blue",
}

CACHE_CATEGORY_STYLES: dict[CacheCategory, str] = {
    CacheCategory.AI_ML: "bold magenta",
    CacheCategory.PACKAGE_MANAGER: "bold yellow",
    CacheCategory.BROWSER: "bold cyan",
    CacheCategory.IDE_MOBILE: "bold blue",
}

CACHE_CATEGORY_LABELS: dict[CacheCategory, str] = {
    CacheCategory.AI_ML: "AI / ML",
    CacheCategory.PACKAGE_MANAGER: "Package Manager",
    CacheCategory.BROWSER: "Browser / E2E",
    CacheCategory.IDE_MOBILE: "IDE / Mobile",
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
    "shield": "🛡️",
    "trash": "🗑️",
    "chart": "📊",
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
    "shield": "[SAFE]",
    "trash": "[TRASH]",
    "chart": "[AUDIT]",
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


def _get_age_style(dt: datetime, now: datetime) -> str:
    age_days = max(0.0, (now - dt).total_seconds() / 86400.0)
    if age_days >= 30:
        return "bold red"
    if age_days >= 7:
        return "yellow"
    return "dim"


def sort_scan_results(
    results: Sequence[ScanResult],
    sort_by: str = "size",
) -> list[ScanResult]:
    """Return scan results sorted by size (largest first), age (oldest first), or path."""
    key = sort_by.lower().strip()
    if key == "age":
        return sorted(results, key=lambda item: (item.activity_time, -item.size_bytes, str(item.path)))
    if key == "path":
        return sorted(results, key=lambda item: (str(item.path).lower(), -item.size_bytes))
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
    sort_by: str = "size",
) -> Table:
    """Build a Rich Table presenting scanned folders with Path, Type, Age, and Size."""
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
    table.add_column("Age", justify="right", no_wrap=True)
    table.add_column("Size", justify="right", style="bold green", no_wrap=True)

    now = datetime.now(tz=timezone.utc)
    sorted_items = sort_scan_results(results, sort_by=sort_by)
    for idx, item in enumerate(sorted_items, start=1):
        type_label = _format_folder_type(item.folder_type)
        type_style = get_folder_style(item.folder_type)
        display_path = _format_display_path(item.path, base_path)
        activity_dt = item.activity_time
        age_label = format_age(activity_dt, now=now)
        age_style = _get_age_style(activity_dt, now)

        row: list[Text | str] = []
        if show_index:
            row.append(str(idx))
        row.append(Text(display_path))
        row.append(Text(type_label, style=type_style))
        row.append(Text(age_label, style=age_style))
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


def show_skipped_tracked_notice(
    tracked_paths: Sequence[Path],
    console: Console | None = None,
) -> None:
    """Notify user when git-tracked build/dist/target folders were protected automatically."""
    if not tracked_paths:
        return
    active_console = console or get_console()
    shield = get_icon("shield", active_console)
    detail = (
        f"skipped {len(tracked_paths)} git-tracked folder(s) to protect source files "
        "(pass --include-tracked to override)"
    )
    notice = Text.assemble((f"{shield} Git guard: ", "bold green"), (detail, "dim"))
    active_console.print(notice)


def show_skipped_active_venv_notice(
    venv_paths: Sequence[Path],
    console: Console | None = None,
) -> None:
    """Notify user when the currently active virtualenv was protected from self-deletion."""
    if not venv_paths:
        return
    active_console = console or get_console()
    shield = get_icon("shield", active_console)
    detail = (
        f"protected {len(venv_paths)} active virtualenv(s) currently in use "
        "(pass --include-active-venv to inspect)"
    )
    notice = Text.assemble((f"{shield} Active env guard: ", "bold green"), (detail, "dim"))
    active_console.print(notice)


def show_skipped_dirty_notice(
    dirty_paths: Sequence[Path],
    console: Console | None = None,
) -> None:
    """Notify user when folders inside dirty Git repos were skipped via `--skip-dirty`."""
    if not dirty_paths:
        return
    active_console = console or get_console()
    shield = get_icon("shield", active_console)
    detail = f"skipped {len(dirty_paths)} folder(s) inside Git repositories with uncommitted changes"
    notice = Text.assemble((f"{shield} Dirty repo guard: ", "bold green"), (detail, "dim"))
    active_console.print(notice)


def show_skipped_locked_notice(
    locked: Sequence[tuple[Path, str]],
    console: Console | None = None,
    limit: int = 5,
) -> None:
    """List folders DevSweep refuses to touch, each with its reason."""
    if not locked:
        return
    active_console = console or get_console()
    title = f"{get_icon('shield', active_console)} {t('locked.title', count=len(locked))}"
    active_console.print(Text(title, style="bold green"))
    for path, reason in locked[:limit]:
        active_console.print(Text.assemble((f"  {path}", ""), (f"  {reason}", "dim")))
    if len(locked) > limit:
        active_console.print(Text(f"  {t('locked.more', count=len(locked) - limit)}", style="dim"))


def show_left_out_notice(items: Sequence[ScanResult], console: Console | None = None) -> None:
    """Say which caution-tier folders the default selection does not include."""
    if not items:
        return
    active_console = console or get_console()
    size = format_size(sum(item.size_bytes for item in items))
    active_console.print(Text(t("caution.left", count=len(items), size=size), style="dim"))


def show_protected_named_volumes_notice(
    protected_names: Sequence[str],
    console: Console | None = None,
) -> None:
    """Notify user when Docker named volumes were excluded by default to protect databases."""
    if not protected_names:
        return
    active_console = console or get_console()
    shield = get_icon("shield", active_console)
    preview = ", ".join(protected_names[:3])
    if len(protected_names) > 3:
        preview = f"{preview} (+{len(protected_names) - 3} more)"
    detail = (
        f"protected {len(protected_names)} named volume(s) ({preview}) from cleanup. "
        "Pass --include-named-volumes to inspect."
    )
    notice = Text.assemble((f"{shield} Docker safety: ", "bold green"), (detail, "dim"))
    active_console.print(notice)


def show_scan_results(
    results: list[ScanResult],
    console: Console | None = None,
    base_path: Path | None = None,
    show_index: bool = False,
    base_paths: Sequence[Path] | None = None,
    sort_by: str = "size",
    summary_only: bool = False,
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

    panel = build_summary_panel(results, base_path=effective_base, base_paths=base_paths)
    if not summary_only:
        table = build_scan_table(
            results, base_path=effective_base, show_index=show_index, sort_by=sort_by
        )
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
    table.add_column("Age", justify="right", no_wrap=True)
    table.add_column("Size", justify="right", style="bold green", no_wrap=True)

    now = datetime.now(tz=timezone.utc)
    for idx, item in enumerate(items, start=1):
        is_selected = idx in selected_indices
        marker = Text("[x]", style="bold green") if is_selected else Text("[ ]", style="dim")
        type_label = _format_folder_type(item.folder_type)
        type_style = get_folder_style(item.folder_type)
        display_path = _format_display_path(item.path, base_path)
        activity_dt = item.activity_time

        table.add_row(
            str(idx),
            marker,
            Text(display_path),
            Text(type_label, style=type_style),
            Text(format_age(activity_dt, now=now), style=_get_age_style(activity_dt, now)),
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
    sort_by: str = "size",
) -> list[ScanResult]:
    """Prompt the user to interactively select folders with Select All / Stale / None."""
    active_console = console or get_console()
    ordered_items = sort_scan_results(results, sort_by=sort_by)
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
                "'all' | 'stale' (>30d) | 'none' | 'done' (or Enter) | 'q' (Cancel)",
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
        if lowered in {"stale", "s"}:
            now = datetime.now(tz=timezone.utc)
            selected_indices = {
                idx
                for idx, item in enumerate(ordered_items, start=1)
                if (now - item.activity_time).total_seconds() >= 30 * 86400
            }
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
    *,
    mode: CleanMode = CleanMode.HOLD,
) -> bool:
    """Ask before anything moves. The wording says whether it can be undone."""
    active_console = console or get_console()
    total_size = sum(item.size_bytes for item in selected)
    verb = {
        CleanMode.HOLD: "move to the holding area",
        CleanMode.TRASH: "move to Trash",
        CleanMode.PERMANENT: "permanently delete",
    }[mode]
    prompt_text = Text.assemble(
        (f"Are you sure you want to {verb} ", "bold yellow"),
        (f"{len(selected)}", "bold red"),
        (" folder(s) (", "bold yellow"),
        (format_size(total_size), "bold red"),
        (")?", "bold yellow"),
    )
    active_console.print(prompt_text)

    try:
        label = "Confirm deletion" if mode is CleanMode.PERMANENT else "Confirm move"
        return Confirm.ask(label, console=active_console, default=False)
    except (EOFError, KeyboardInterrupt):
        return False


@contextmanager
def deletion_progress(
    total: int,
    console: Console,
    *,
    mode: CleanMode = CleanMode.HOLD,
) -> Iterator[Callable[[Path, int, int], None]]:
    """Display a Rich progress bar during folder deletion/trashing and yield a callback."""
    encoding = (console.encoding or "").lower()
    spinner_name = "dots" if encoding.startswith("utf") and not console.no_color else "line"
    verb = {
        CleanMode.HOLD: "Moving aside",
        CleanMode.TRASH: "Moving to Trash",
        CleanMode.PERMANENT: "Deleting",
    }[mode]

    with Progress(
        SpinnerColumn(spinner_name=spinner_name, style="yellow"),
        TextColumn("[bold yellow]{task.description}[/bold yellow]"),
        BarColumn(),
        MofNCompleteColumn(),
        transient=True,
        console=console,
    ) as progress:
        task_id = progress.add_task(f"{verb} folders...", total=max(total, 1))

        def _on_progress(current_path: Path, index: int, total_items: int) -> None:
            safe_name = escape(current_path.name or str(current_path))
            progress.update(
                task_id,
                completed=index - 1,
                description=f"{verb} {safe_name} ({index}/{total_items})...",
            )

        yield _on_progress
        progress.update(task_id, completed=max(total, 1))


def _after_cleanup_lines(result: DeleteResult) -> list[tuple[str, str]]:
    """Say what really happened to the drive, and how to go back."""
    if result.mode is CleanMode.HOLD and result.hold_id is not None:
        return [
            (t("hold.not_freed"), "yellow"),
            (t("hold.undo", id=result.hold_id), "green"),
        ]
    if result.mode is CleanMode.TRASH:
        return [
            (t("trash.not_freed"), "yellow"),
            ("Restorable: Yes (OS Trash / Recycle Bin)", "green"),
        ]
    lines = [("Restorable: No (permanent deletion)", "dim")]
    if result.disk_freed_bytes is not None:
        lines.insert(0, (t("freed.real", size=format_size(result.disk_freed_bytes)), "bold green"))
    return lines


def show_delete_summary(
    result: DeleteResult,
    console: Console | None = None,
    base_path: Path | None = None,
    cleanup_id: str | None = None,
) -> None:
    """Display a transactional summary report after folder deletion/trashing completes."""
    active_console = console or get_console()
    tx_status = result.status
    status_label = tx_status.value.replace("_", " ").upper()
    status_style = (
        "bold green"
        if tx_status == CleanupStatus.SUCCESS
        else (
            "bold yellow"
            if tx_status in {CleanupStatus.PARTIAL_SUCCESS, CleanupStatus.DRY_RUN, CleanupStatus.NOTHING_TO_CLEAN}
            else "bold red"
        )
    )

    summary_text = Text()
    summary_text.append("Status: ", style="bold")
    summary_text.append(f"{status_label}", style=status_style)
    if cleanup_id:
        summary_text.append(f"   |   ID: {cleanup_id}", style="dim")
    summary_text.append("\n")

    action_label = {
        CleanMode.HOLD: t("hold.moved"),
        CleanMode.TRASH: "Moved to Trash: ",
        CleanMode.PERMANENT: "Deleted: ",
    }[result.mode]
    summary_text.append(action_label, style="bold")
    summary_text.append(
        f"{result.deleted_count} folder(s), {format_size(result.freed_bytes)}\n", style="bold cyan"
    )
    summary_text.append("Errors: ", style="bold")
    summary_text.append(
        str(result.failed_count),
        style="bold red" if result.failed_count > 0 else "bold green",
    )
    if result.skipped_count > 0:
        summary_text.append("   |   ", style="dim")
        summary_text.append("Skipped: ", style="bold")
        summary_text.append(str(result.skipped_count), style="bold yellow")
    if result.deleted_count > 0:
        for line, style in _after_cleanup_lines(result):
            summary_text.append(f"\n{line}", style=style)

    if tx_status == CleanupStatus.FAILED:
        border_style = "red"
    elif tx_status == CleanupStatus.PARTIAL_SUCCESS or result.skipped_count > 0:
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


# ---- Docker UI ----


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
        status_style = "bold red" if item.is_named_volume else "dim"
        row.append(Text(item.status or "-", style=status_style))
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
    named_count = sum(1 for item in selected if item.is_named_volume)
    if named_count > 0:
        warn_icon = get_icon("warn", active_console)
        active_console.print(
            Text(
                f"{warn_icon} WARNING: Selection includes {named_count} NAMED volume(s) "
                "which may contain database data!",
                style="bold red",
            )
        )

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


# ---- Global / AI Caches UI ----


def build_global_cache_table(
    items: Sequence[GlobalCacheItem],
    selected_indices: set[int] | None = None,
) -> Table:
    """Build a Rich Table displaying discovered global developer and AI/ML caches."""
    is_selectable = selected_indices is not None
    table = Table(
        title="Select Global Caches to Clean" if is_selectable else "Global Developer & AI Caches",
        box=box.ROUNDED,
        header_style="bold white",
        border_style="bright_black",
        expand=False,
    )
    if is_selectable:
        table.add_column("#", justify="right", style="dim", no_wrap=True)
        table.add_column("Selected", justify="center", no_wrap=True)
    table.add_column("Cache", style="white", overflow="fold")
    table.add_column("Category", no_wrap=True)
    table.add_column("Path", style="dim", overflow="fold")
    table.add_column("Size", justify="right", style="bold green", no_wrap=True)

    for idx, item in enumerate(items, start=1):
        row: list[Text | str] = []
        if is_selectable and selected_indices is not None:
            row.append(str(idx))
            row.append(
                Text("[x]", style="bold green")
                if idx in selected_indices
                else Text("[ ]", style="dim")
            )
        label = item.name if item.safe_direct_delete else f"{item.name} [tool-managed]"
        row.append(Text(label))
        row.append(
            Text(
                CACHE_CATEGORY_LABELS.get(item.category, item.category.value),
                style=CACHE_CATEGORY_STYLES.get(item.category, "white"),
            )
        )
        row.append(Text(str(item.path)))
        row.append(Text(format_size(item.size_bytes), style="bold green"))
        table.add_row(*row)

    return table


def show_global_caches(
    items: Sequence[GlobalCacheItem],
    console: Console | None = None,
) -> None:
    """Render discovered global developer and AI/ML caches."""
    active_console = console or get_console()
    if not items:
        active_console.print(
            Panel(
                Text(
                    "No reclaimable global developer or AI caches found (0 items, 0 B).",
                    style="green",
                ),
                title="Global Cache Summary",
                border_style="green",
                box=box.ROUNDED,
                expand=False,
            )
        )
        return

    active_console.print(build_global_cache_table(items))
    total_bytes = sum(item.size_bytes for item in items)
    summary = Text()
    summary.append("Caches found: ", style="bold")
    summary.append(f"{len(items)}", style="bold cyan")
    summary.append("   |   ", style="dim")
    summary.append("Total reclaimable: ", style="bold")
    summary.append(format_size(total_bytes), style="bold green")
    active_console.print(
        Panel(summary, title="Global Cache Summary", border_style="cyan", box=box.ROUNDED, expand=False)
    )


def select_global_caches_interactive(
    items: Sequence[GlobalCacheItem],
    console: Console | None = None,
) -> list[GlobalCacheItem]:
    """Interactively select global developer/AI caches to clean."""
    active_console = console or get_console()
    ordered = list(items)
    if not ordered:
        return []

    total = len(ordered)
    selected_indices: set[int] = set()

    while True:
        active_console.print(build_global_cache_table(ordered, selected_indices=selected_indices))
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
                "'all' | 'none' | 'done' (or Enter) | 'q' (Cancel)",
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


def confirm_global_clean(
    selected: Sequence[GlobalCacheItem],
    console: Console | None = None,
    *,
    use_trash: bool = False,
) -> bool:
    """Confirm global cache cleanup."""
    active_console = console or get_console()
    total_size = sum(item.size_bytes for item in selected)
    verb = "move to Trash / clean" if use_trash else "clean"
    prompt_text = Text.assemble(
        (f"Are you sure you want to {verb} ", "bold yellow"),
        (f"{len(selected)}", "bold red"),
        (" global cache(s) (", "bold yellow"),
        (format_size(total_size), "bold red"),
        (")?", "bold yellow"),
    )
    active_console.print(prompt_text)

    try:
        return Confirm.ask("Confirm global cache cleanup", console=active_console, default=False)
    except (EOFError, KeyboardInterrupt):
        return False


@contextmanager
def global_clean_progress(
    total: int,
    console: Console,
) -> Iterator[Callable[[GlobalCacheItem, int, int], None]]:
    """Display progress bar while cleaning global caches."""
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
        task_id = progress.add_task("Cleaning global caches...", total=max(total, 1))

        def _on_progress(item: GlobalCacheItem, index: int, total_items: int) -> None:
            progress.update(
                task_id,
                completed=index - 1,
                description=f"Cleaning {escape(item.name)} ({index}/{total_items})...",
            )

        yield _on_progress
        progress.update(task_id, completed=max(total, 1))


def show_global_clean_summary(
    result: GlobalCleanResult,
    console: Console | None = None,
) -> None:
    """Render summary after global cache cleanup."""
    active_console = console or get_console()
    summary_text = Text()
    summary_text.append("Cleaned: ", style="bold")
    summary_text.append(f"{result.cleaned_count} cache(s)\n", style="bold cyan")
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

    border = "red" if result.failed_count else ("yellow" if result.skipped_count else "green")
    active_console.print(
        Panel(
            summary_text,
            title="Global Cache Cleanup Summary",
            border_style=border,
            box=box.ROUNDED,
            expand=False,
        )
    )
    for name, reason in result.failed:
        active_console.print(Text.assemble(("  [Failed] ", "bold red"), (f"{name}: {reason}", "")))
    for name, reason in result.skipped:
        active_console.print(Text.assemble(("  [Skipped] ", "bold yellow"), (f"{name}: {reason}", "")))


# ---- Unified Audit Dashboard & Stats UI ----


def show_audit_dashboard(
    *,
    project_items: Sequence[ScanResult],
    global_items: Sequence[GlobalCacheItem],
    docker_items: Sequence[DockerResource],
    docker_available: bool,
    disk_free_bytes: int | None = None,
    disk_total_bytes: int | None = None,
    top_n: int = 10,
    comparison: AuditComparison | None = None,
    recommendations: RecommendationSummary | None = None,
    console: Console | None = None,
) -> None:
    """Render the unified DevSweep Audit X-Ray dashboard across all bloat categories."""
    active_console = console or get_console()
    proj_bytes = sum(i.size_bytes for i in project_items)
    ai_items = [i for i in global_items if i.category == CacheCategory.AI_ML]
    pkg_items = [i for i in global_items if i.category != CacheCategory.AI_ML]
    ai_bytes = sum(i.size_bytes for i in ai_items)
    pkg_bytes = sum(i.size_bytes for i in pkg_items)
    docker_bytes = sum(i.size_bytes for i in docker_items)
    total_bytes = proj_bytes + ai_bytes + pkg_bytes + docker_bytes

    buckets: list[tuple[str, int, int, str, str]] = [
        ("Project Artifacts", len(project_items), proj_bytes, "bold yellow", "devsweep clean -i"),
        ("Global Caches", len(pkg_items), pkg_bytes, "bold cyan", "devsweep global clean -i"),
        ("AI / ML Caches", len(ai_items), ai_bytes, "bold magenta", "devsweep global clean -c ai"),
        (
            "Docker Unused" if docker_available else "Docker (offline)",
            len(docker_items),
            docker_bytes,
            "bold blue",
            "devsweep docker clean -i",
        ),
    ]

    bar_char = "█" if _supports_unicode_icons(active_console) else "#"
    empty_char = "░" if _supports_unicode_icons(active_console) else "-"
    bar_width = 16

    table = Table(
        title="DevSweep Disk Audit X-Ray",
        box=box.ROUNDED,
        header_style="bold white",
        border_style="bright_black",
        expand=False,
    )
    table.add_column("Category", style="bold")
    table.add_column("Items", justify="right", no_wrap=True)
    table.add_column("Reclaimable", justify="right", style="bold green", no_wrap=True)
    table.add_column("Share", no_wrap=True)
    table.add_column("Next Step", style="dim")

    for label, count, size, style, cmd in buckets:
        ratio = (size / total_bytes) if total_bytes > 0 else 0.0
        filled = round(ratio * bar_width)
        bar = bar_char * filled + empty_char * (bar_width - filled)
        pct = f"{ratio * 100:4.0f}%"
        table.add_row(
            Text(label, style=style),
            str(count),
            Text(format_size(size), style="bold green" if size > 0 else "dim"),
            Text.assemble((bar, style if size > 0 else "dim"), (f" {pct}", "dim")),
            Text(cmd if size > 0 else "-"),
        )

    active_console.print(table)

    risk_entries, top_consumers = _collect_audit_insights(
        project_items=project_items,
        global_items=global_items,
        docker_items=docker_items,
        top_n=top_n,
    )
    risk_breakdown = summarize_risk_breakdown(risk_entries) if risk_entries else {}
    protected_bytes = (
        int(risk_breakdown[RiskLevel.PROTECTED.value]["size_bytes"])
        if RiskLevel.PROTECTED.value in risk_breakdown
        else 0
    )

    summary = Text()
    if disk_free_bytes is not None and disk_total_bytes is not None and disk_total_bytes > 0:
        disk_used = max(0, disk_total_bytes - disk_free_bytes)
        used_pct = (disk_used / disk_total_bytes) * 100.0
        after_free = min(disk_total_bytes, disk_free_bytes + total_bytes)
        summary.append("Total capacity:    ", style="bold")
        summary.append(f"{format_size(disk_total_bytes)}\n", style="white")
        summary.append("Disk used:         ", style="bold")
        summary.append(f"{format_size(disk_used)} ({used_pct:.1f}%)\n", style="cyan")
        summary.append("Disk free now:     ", style="bold")
        summary.append(f"{format_size(disk_free_bytes)}\n", style="yellow")
        summary.append("Potential cleanup: ", style="bold")
        summary.append(f"{format_size(total_bytes)}\n", style="bold green")
        if protected_bytes > 0:
            summary.append("Protected data:    ", style="bold")
            summary.append(f"{format_size(protected_bytes)}\n", style="bold red")
        summary.append("Estimated free (after sweep): ", style="bold")
        summary.append(f"{format_size(after_free)}", style="bold green")
        summary.append(f" / {format_size(disk_total_bytes)}", style="dim")
    else:
        summary.append("Total reclaimable: ", style="bold")
        summary.append(format_size(total_bytes), style="bold green")
        if protected_bytes > 0:
            summary.append("\nProtected data:    ", style="bold")
            summary.append(format_size(protected_bytes), style="bold red")

    active_console.print(
        Panel(
            summary,
            title="Disk Health Overview",
            border_style="cyan",
            box=box.ROUNDED,
            expand=False,
        )
    )

    if risk_entries:
        risk_lines = Text()
        for idx, level in enumerate(RiskLevel):
            bucket = risk_breakdown[level.value]
            if idx > 0:
                risk_lines.append("\n")
            risk_lines.append(f"[{level.value.upper():11s}] ", style=RISK_STYLES[level])
            risk_lines.append(f"{bucket['count']:>3d} item(s)   ", style="cyan")
            risk_lines.append(format_size(bucket["size_bytes"]), style="bold white")
        active_console.print(
            Panel(
                risk_lines,
                title="Risk Classification Breakdown",
                border_style="blue",
                box=box.ROUNDED,
                expand=False,
            )
        )

    if top_consumers:
        top_table = Table(
            title=f"Top {len(top_consumers)} Space Consumers & Recommendations",
            box=box.ROUNDED,
            header_style="bold white",
            border_style="bright_black",
            expand=False,
        )
        top_table.add_column("#", justify="right", style="dim", no_wrap=True)
        top_table.add_column("Item", style="white", overflow="fold")
        top_table.add_column("Source", style="cyan", no_wrap=True)
        top_table.add_column("Risk", no_wrap=True)
        top_table.add_column("Size", justify="right", style="bold green", no_wrap=True)
        top_table.add_column("Recommendation", style="dim")

        for rank, entry in enumerate(top_consumers, start=1):
            lvl = RiskLevel(str(entry["risk_level"]))
            top_table.add_row(
                str(rank),
                Text(str(entry["name"])),
                Text(str(entry["source"])),
                Text(lvl.value.upper(), style=RISK_STYLES[lvl]),
                Text(str(entry["size_human"])),
                Text(str(entry["recommended_action"])),
            )
        active_console.print(top_table)

    if comparison is not None:
        show_audit_comparison(comparison, console=active_console)

    if recommendations is not None and recommendations.recommendations:
        show_recommendations_panel(recommendations, console=active_console)


def show_recommendations_panel(
    summary: RecommendationSummary,
    console: Console | None = None,
) -> None:
    """Render rule-based cleanup recommendations and conservative recovery estimate."""
    active_console = console or get_console()
    if not summary.recommendations:
        active_console.print(
            Panel(
                Text("Everything looks clean — no cleanup recommendations right now.", style="green"),
                title="DevSweep Recommendations",
                border_style="green",
                box=box.ROUNDED,
                expand=False,
            )
        )
        return

    table = Table(
        title="DevSweep Cleanup Recommendations",
        box=box.ROUNDED,
        header_style="bold white",
        border_style="bright_black",
        expand=False,
    )
    table.add_column("#", justify="right", style="dim", no_wrap=True)
    table.add_column("Opportunity", style="bold white", overflow="fold")
    table.add_column("Items", justify="right", style="cyan", no_wrap=True)
    table.add_column("Size", justify="right", style="bold green", no_wrap=True)
    table.add_column("Risk", no_wrap=True)
    table.add_column("Action", no_wrap=True)
    table.add_column("Suggested Command", style="dim", overflow="fold")

    for rec in summary.recommendations:
        action_style = (
            "bold green"
            if rec.recommendation == "Clean"
            else "bold yellow"
            if rec.recommendation == "Review"
            else "bold dark_orange"
        )
        table.add_row(
            str(rec.rank),
            rec.title,
            str(rec.item_count),
            format_size(rec.size_bytes),
            Text(rec.risk_level.value.upper(), style=RISK_STYLES[rec.risk_level]),
            Text(rec.recommendation, style=action_style),
            rec.command,
        )

    active_console.print(table)
    footer = Text()
    footer.append("Recommended immediate recovery: ", style="bold")
    footer.append(format_size(summary.recommended_recovery_bytes), style="bold green")
    footer.append("   |   ", style="dim")
    footer.append("Total analyzed: ", style="bold")
    footer.append(format_size(summary.total_analyzed_bytes), style="cyan")
    active_console.print(
        Panel(
            footer,
            title="Recommendation Summary",
            border_style="green",
            box=box.ROUNDED,
            expand=False,
        )
    )


def _recommendations_to_dict(summary: RecommendationSummary) -> dict[str, object]:
    return {
        "recommended_recovery_bytes": summary.recommended_recovery_bytes,
        "recommended_recovery_human": format_size(summary.recommended_recovery_bytes),
        "total_analyzed_bytes": summary.total_analyzed_bytes,
        "total_analyzed_human": format_size(summary.total_analyzed_bytes),
        "items": [
            {
                "rank": rec.rank,
                "title": rec.title,
                "category": rec.category,
                "item_count": rec.item_count,
                "size_bytes": rec.size_bytes,
                "size_human": format_size(rec.size_bytes),
                "risk_level": rec.risk_level.value,
                "recommendation": rec.recommendation,
                "rationale": rec.rationale,
                "command": rec.command,
            }
            for rec in summary.recommendations
        ],
    }


def format_recommendations_json(summary: RecommendationSummary) -> str:
    """Serialize rule-based cleanup recommendations into machine-readable JSON."""
    payload: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        **_recommendations_to_dict(summary),
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def show_audit_comparison(
    comparison: AuditComparison,
    console: Console | None = None,
) -> None:
    """Render a Rich table comparing current audit disk usage against the previous snapshot."""
    active_console = console or get_console()
    rows = comparison.stacks if comparison.stacks else comparison.categories
    table = Table(
        title=f"Disk Usage Comparison (vs {comparison.previous_timestamp[:19].replace('T', ' ')} UTC)",
        box=box.ROUNDED,
        header_style="bold white",
        border_style="bright_black",
        expand=False,
    )
    table.add_column("Category", style="bold white")
    table.add_column("Previous", justify="right", style="dim", no_wrap=True)
    table.add_column("Current", justify="right", style="cyan", no_wrap=True)
    table.add_column("Change", justify="right", no_wrap=True)

    for diff in rows:
        delta_style = (
            "bold red"
            if diff.delta_bytes > 0
            else "bold green"
            if diff.delta_bytes < 0
            else "dim"
        )
        table.add_row(
            diff.category,
            format_size(diff.previous_bytes),
            format_size(diff.current_bytes),
            Text(format_signed_delta(diff.delta_bytes), style=delta_style),
        )

    total_style = (
        "bold red"
        if comparison.total_delta_bytes > 0
        else "bold green"
        if comparison.total_delta_bytes < 0
        else "dim"
    )
    table.add_section()
    table.add_row(
        Text("Total Reclaimable", style="bold"),
        format_size(comparison.total_previous_bytes),
        format_size(comparison.total_current_bytes),
        Text(format_signed_delta(comparison.total_delta_bytes), style=total_style),
    )
    active_console.print(table)
    if comparison.fastest_growing:
        active_console.print(
            Text.assemble(
                ("Fastest growing: ", "bold"),
                (comparison.fastest_growing, "bold yellow"),
            )
        )


def _collect_audit_insights(
    *,
    project_items: Sequence[ScanResult],
    global_items: Sequence[GlobalCacheItem],
    docker_items: Sequence[DockerResource],
    top_n: int = 10,
) -> tuple[list[tuple[RiskLevel, int]], list[dict[str, object]]]:
    """Compute unified risk breakdown entries and top-N space consumers across all categories."""
    risk_entries: list[tuple[RiskLevel, int]] = []
    consumers: list[dict[str, object]] = []

    for item in project_items:
        assessment = classify_risk(item)
        risk_entries.append((assessment.level, item.size_bytes))
        consumers.append(
            {
                "name": str(item.path),
                "source": "project",
                "size_bytes": item.size_bytes,
                "size_human": format_size(item.size_bytes),
                "risk_level": assessment.level.value,
                "recommended_action": assessment.recommended_action,
            }
        )

    for gc in global_items:
        assessment = classify_global_cache_risk(gc)
        risk_entries.append((assessment.level, gc.size_bytes))
        consumers.append(
            {
                "name": gc.name,
                "source": gc.category.value,
                "size_bytes": gc.size_bytes,
                "size_human": format_size(gc.size_bytes),
                "risk_level": assessment.level.value,
                "recommended_action": assessment.recommended_action,
            }
        )

    for dr in docker_items:
        assessment = classify_docker_risk(dr)
        risk_entries.append((assessment.level, dr.size_bytes))
        consumers.append(
            {
                "name": dr.name,
                "source": f"docker:{dr.resource_type.value}",
                "size_bytes": dr.size_bytes,
                "size_human": format_size(dr.size_bytes),
                "risk_level": assessment.level.value,
                "recommended_action": assessment.recommended_action,
            }
        )

    consumers.sort(key=lambda c: int(c["size_bytes"]), reverse=True)  # type: ignore[call-overload]
    return risk_entries, consumers[: max(0, top_n)]


def show_stats_panel(
    summary: dict[str, object],
    console: Console | None = None,
) -> None:
    """Render DevSweep lifetime disk-savings stats."""
    active_console = console or get_console()
    total_sweeps = int(summary.get("total_sweeps", 0))  # type: ignore[call-overload]
    total_items = int(summary.get("total_items_cleaned", 0))  # type: ignore[call-overload]
    total_freed = int(summary.get("total_freed_bytes", 0))  # type: ignore[call-overload]
    biggest = int(summary.get("biggest_sweep_bytes", 0))  # type: ignore[call-overload]

    if total_sweeps == 0:
        active_console.print(
            Panel(
                Text(
                    "No cleanup runs recorded yet. Run `devsweep clean` or `devsweep docker clean` "
                    "to start tracking reclaimed disk space!",
                    style="dim",
                ),
                title="DevSweep Lifetime Stats",
                border_style="cyan",
                box=box.ROUNDED,
                expand=False,
            )
        )
        return

    body = Text()
    body.append("Lifetime reclaimed: ", style="bold")
    body.append(f"{format_size(total_freed)}\n", style="bold green")
    body.append("Total sweeps:       ", style="bold")
    body.append(f"{total_sweeps}", style="bold cyan")
    body.append("   |   ", style="dim")
    body.append("Items cleaned: ", style="bold")
    body.append(f"{total_items}\n", style="bold cyan")
    body.append("Biggest single win: ", style="bold")
    body.append(format_size(biggest), style="bold yellow")

    active_console.print(
        Panel(
            body,
            title="DevSweep Lifetime Stats",
            border_style="green",
            box=box.ROUNDED,
            expand=False,
        )
    )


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


# ---- JSON Formatters ----


def format_scan_results_json(
    results: Sequence[ScanResult],
    targets: Sequence[Path] | None = None,
    *,
    sort_by: str = "size",
    locked: Sequence[tuple[Path, str]] = (),
) -> str:
    """Serialize discovered folder scan results into a deterministic JSON payload."""
    ordered = sort_scan_results(results, sort_by=sort_by)
    total_reclaimable = sum(item.size_bytes for item in ordered)
    payload: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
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
                "activity_time": item.activity_time.isoformat(),
                "marker_verified": item.marker_verified,
                "risk_level": item.risk_level.value,
                "risk_reason": item.risk_reason,
                "in_use": item.in_use,
                "shared_bytes": item.shared_bytes,
                "rebuild_command": item.rebuild_command,
                "rebuild_note": item.rebuild_note,
            }
            for item in ordered
        ],
        "locked": [{"path": str(path), "reason": reason} for path, reason in locked],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def format_docker_results_json(
    resources: Sequence[DockerResource],
    *,
    protected_named_volumes: Sequence[str] = (),
) -> str:
    """Serialize unused Docker scan results into a deterministic JSON payload."""
    ordered = list(resources)
    total_reclaimable = sum(item.size_bytes for item in ordered)
    payload: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "count": len(ordered),
        "total_reclaimable_bytes": total_reclaimable,
        "total_reclaimable_human": format_size(total_reclaimable),
        "protected_named_volumes": list(protected_named_volumes),
        "resources": [
            {
                "resource_id": item.resource_id,
                "name": item.name,
                "resource_type": item.resource_type.value,
                "size_bytes": item.size_bytes,
                "size_human": format_size(item.size_bytes),
                "status": item.status,
                "is_named_volume": item.is_named_volume,
            }
            for item in ordered
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def format_global_caches_json(items: Sequence[GlobalCacheItem]) -> str:
    """Serialize discovered global developer and AI/ML caches into JSON."""
    ordered = list(items)
    total_reclaimable = sum(item.size_bytes for item in ordered)
    payload: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "count": len(ordered),
        "total_reclaimable_bytes": total_reclaimable,
        "total_reclaimable_human": format_size(total_reclaimable),
        "caches": [
            {
                "cache_id": item.cache_id,
                "name": item.name,
                "category": item.category.value,
                "path": str(item.path),
                "size_bytes": item.size_bytes,
                "size_human": format_size(item.size_bytes),
                "description": item.description,
                "safe_direct_delete": item.safe_direct_delete,
                "native_clean_cmd": list(item.native_clean_cmd) if item.native_clean_cmd else None,
            }
            for item in ordered
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def format_audit_json(
    *,
    project_items: Sequence[ScanResult],
    global_items: Sequence[GlobalCacheItem],
    docker_items: Sequence[DockerResource],
    docker_available: bool,
    disk_free_bytes: int | None = None,
    disk_total_bytes: int | None = None,
    top_n: int = 10,
    comparison: AuditComparison | None = None,
    recommendations: RecommendationSummary | None = None,
) -> str:
    """Serialize unified audit dashboard into machine-readable JSON."""
    proj_bytes = sum(i.size_bytes for i in project_items)
    global_bytes = sum(i.size_bytes for i in global_items)
    docker_bytes = sum(i.size_bytes for i in docker_items)
    total_bytes = proj_bytes + global_bytes + docker_bytes

    risk_entries, top_consumers = _collect_audit_insights(
        project_items=project_items,
        global_items=global_items,
        docker_items=docker_items,
        top_n=top_n,
    )
    risk_breakdown = summarize_risk_breakdown(risk_entries)
    protected_bytes = int(risk_breakdown[RiskLevel.PROTECTED.value]["size_bytes"])
    disk_used_bytes = (
        max(0, disk_total_bytes - disk_free_bytes)
        if disk_free_bytes is not None and disk_total_bytes is not None
        else None
    )
    estimated_free_bytes = (
        min(disk_total_bytes, disk_free_bytes + total_bytes)
        if disk_free_bytes is not None and disk_total_bytes is not None
        else None
    )

    payload: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "total_reclaimable_bytes": total_bytes,
        "total_reclaimable_human": format_size(total_bytes),
        "protected_bytes": protected_bytes,
        "disk_used_bytes": disk_used_bytes,
        "disk_free_bytes": disk_free_bytes,
        "disk_total_bytes": disk_total_bytes,
        "estimated_free_bytes": estimated_free_bytes,
        "categories": {
            "projects": {"count": len(project_items), "bytes": proj_bytes},
            "global_caches": {"count": len(global_items), "bytes": global_bytes},
            "docker": {
                "available": docker_available,
                "count": len(docker_items),
                "bytes": docker_bytes,
            },
        },
        "risk_breakdown": risk_breakdown,
        "top_consumers": top_consumers,
    }
    if comparison is not None:
        payload["comparison"] = {
            "previous_timestamp": comparison.previous_timestamp,
            "current_timestamp": comparison.current_timestamp,
            "total_previous_bytes": comparison.total_previous_bytes,
            "total_current_bytes": comparison.total_current_bytes,
            "total_delta_bytes": comparison.total_delta_bytes,
            "total_delta_human": format_signed_delta(comparison.total_delta_bytes),
            "fastest_growing": comparison.fastest_growing,
            "stacks": [
                {
                    "category": d.category,
                    "previous_bytes": d.previous_bytes,
                    "current_bytes": d.current_bytes,
                    "delta_bytes": d.delta_bytes,
                    "delta_human": format_signed_delta(d.delta_bytes),
                    "status": d.status,
                }
                for d in comparison.stacks
            ],
        }
    if recommendations is not None:
        payload["recommendations"] = _recommendations_to_dict(recommendations)
    return json.dumps(payload, indent=2, ensure_ascii=False)


def format_history_json(entries: Sequence[SweepHistoryEntry]) -> str:
    """Serialize cleanup transaction history list into JSON."""
    payload: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "count": len(entries),
        "entries": [_history_entry_to_dict(e) for e in entries],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def _is_still_restorable(entry: SweepHistoryEntry) -> bool:
    """A held cleanup stops being restorable once it is purged or put back."""
    if entry.hold_id is None:
        return entry.restorable
    hold = find_hold(entry.hold_id)
    return hold is not None and bool(hold.present)


def _restore_hint(entry: SweepHistoryEntry) -> str | None:
    if not _is_still_restorable(entry):
        return None
    if entry.hold_id is not None:
        return f"devsweep undo {entry.hold_id}"
    return get_trash_restore_hint()


def format_history_entry_json(entry: SweepHistoryEntry) -> str:
    """Serialize a single cleanup transaction entry into JSON."""
    payload: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "restore_hint": _restore_hint(entry),
        **_history_entry_to_dict(entry),
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def _history_entry_to_dict(entry: SweepHistoryEntry) -> dict[str, object]:
    return {
        "cleanup_id": entry.cleanup_id,
        "timestamp": entry.timestamp,
        "command": entry.command,
        "status": entry.status,
        "items_cleaned": entry.items_cleaned,
        "failed_count": entry.failed_count,
        "skipped_count": entry.skipped_count,
        "freed_bytes": entry.freed_bytes,
        "freed_human": format_size(entry.freed_bytes),
        "used_trash": entry.used_trash,
        "restorable": _is_still_restorable(entry),
        "hold_id": entry.hold_id,
        "items": [
            {
                "path": rec.path,
                "size_bytes": rec.size_bytes,
                "size_human": format_size(rec.size_bytes),
                "risk_level": rec.risk_level,
                "action": rec.action,
                "outcome": rec.outcome,
                "restorable": rec.restorable,
                "timestamp": rec.timestamp,
                "error": rec.error,
            }
            for rec in entry.items
        ],
    }


def show_history_table(
    entries: Sequence[SweepHistoryEntry],
    console: Console | None = None,
) -> None:
    """Render a Rich table of recorded cleanup transactions."""
    active_console = console or get_console()
    if not entries:
        active_console.print(
            Panel(
                Text("No cleanup transactions recorded yet.", style="dim"),
                title="DevSweep Cleanup History",
                border_style="cyan",
                box=box.ROUNDED,
                expand=False,
            )
        )
        return

    table = Table(
        title="DevSweep Cleanup History",
        box=box.ROUNDED,
        header_style="bold white",
        border_style="bright_black",
        expand=False,
    )
    table.add_column("Cleanup ID", style="bold cyan", no_wrap=True, min_width=12)
    table.add_column("Timestamp", style="dim", no_wrap=True)
    table.add_column("Command", style="white", no_wrap=True)
    table.add_column("Status", no_wrap=True)
    table.add_column("Cleaned", justify="right", no_wrap=True)
    table.add_column("Failed", justify="right", no_wrap=True)
    table.add_column("Freed", justify="right", style="bold green", no_wrap=True)
    table.add_column("Restorable", justify="center", no_wrap=True)

    for entry in entries:
        st_label = entry.status.replace("_", " ").upper()
        st_style = (
            "bold green"
            if entry.status == CleanupStatus.SUCCESS.value
            else ("bold yellow" if entry.status == CleanupStatus.PARTIAL_SUCCESS.value else "bold red")
        )
        table.add_row(
            entry.cleanup_id,
            entry.timestamp[:19].replace("T", " "),
            entry.command,
            Text(st_label, style=st_style),
            str(entry.items_cleaned),
            Text(str(entry.failed_count), style="bold red" if entry.failed_count > 0 else "dim"),
            format_size(entry.freed_bytes),
            Text("Yes (undo)" if entry.hold_id else "Yes (Trash)", style="green")
            if _is_still_restorable(entry)
            else Text("No", style="dim"),
        )
    active_console.print(table)
    active_console.print(
        Text("Tip: Run `devsweep history show <cleanup_id>` for full per-item transaction details.", style="dim")
    )


def show_history_entry_detail(
    entry: SweepHistoryEntry,
    console: Console | None = None,
) -> None:
    """Render full per-item breakdown and restore guidance for a single cleanup transaction."""
    active_console = console or get_console()
    header = Text()
    header.append("Cleanup ID: ", style="bold")
    header.append(f"{entry.cleanup_id}\n", style="bold cyan")
    header.append("Timestamp:  ", style="bold")
    header.append(f"{entry.timestamp}\n", style="white")
    header.append("Command:    ", style="bold")
    header.append(f"{entry.command}   |   ", style="white")
    header.append("Status: ", style="bold")
    header.append(f"{entry.status.replace('_', ' ').upper()}\n", style="bold green" if entry.status == "success" else "bold yellow")
    header.append("Freed:      ", style="bold")
    header.append(f"{format_size(entry.freed_bytes)}   |   ", style="bold green")
    header.append("Restorable: ", style="bold")
    hint = _restore_hint(entry)
    header.append("Yes" if hint else "No", style="green" if hint else "dim")
    if hint:
        header.append(f"\nRestore:    {hint}", style="cyan")

    active_console.print(
        Panel(header, title=f"Cleanup Transaction {entry.cleanup_id}", border_style="cyan", box=box.ROUNDED, expand=False)
    )

    if not entry.items:
        active_console.print(Text("No per-item breakdown recorded for this run.", style="dim"))
        return

    table = Table(
        title="Processed Items",
        box=box.ROUNDED,
        header_style="bold white",
        border_style="bright_black",
        expand=False,
    )
    table.add_column("Path", style="white", overflow="fold")
    table.add_column("Risk", no_wrap=True)
    table.add_column("Action", no_wrap=True)
    table.add_column("Outcome", no_wrap=True)
    table.add_column("Size", justify="right", no_wrap=True)
    table.add_column("Restorable", justify="center", no_wrap=True)
    table.add_column("Note / Error", style="dim", overflow="fold")

    for rec in entry.items:
        try:
            lvl = RiskLevel(rec.risk_level)
            risk_text = Text(lvl.value.upper(), style=RISK_STYLES[lvl])
        except ValueError:
            risk_text = Text(rec.risk_level.upper())
        out_style = "green" if rec.outcome == "cleaned" else ("red" if rec.outcome == "failed" else "yellow")
        table.add_row(
            rec.path,
            risk_text,
            rec.action,
            Text(rec.outcome.upper(), style=out_style),
            format_size(rec.size_bytes),
            Text("Yes", style="green") if rec.restorable else Text("No", style="dim"),
            rec.error or "-",
        )
    active_console.print(table)


def format_stats_json(summary: dict[str, object]) -> str:
    """Serialize lifetime cleanup statistics into JSON."""
    total_freed = int(summary.get("total_freed_bytes", 0))  # type: ignore[call-overload]
    biggest = int(summary.get("biggest_sweep_bytes", 0))  # type: ignore[call-overload]
    payload: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        **summary,
        "total_freed_human": format_size(total_freed),
        "biggest_sweep_human": format_size(biggest),
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


# ---- Granular Ollama & HuggingFace Hub UI ----


def build_ollama_table(
    models: Sequence[OllamaModel],
    selected_indices: set[int] | None = None,
) -> Table:
    """Build a Rich Table displaying installed local Ollama models."""
    is_selectable = selected_indices is not None
    table = Table(
        title="Select Ollama Models to Remove" if is_selectable else "Installed Ollama Models",
        box=box.ROUNDED,
        header_style="bold white",
        border_style="bright_black",
        expand=False,
    )
    if is_selectable:
        table.add_column("#", justify="right", style="dim", no_wrap=True)
        table.add_column("Selected", justify="center", no_wrap=True)
    table.add_column("Model", style="bold magenta", overflow="fold")
    table.add_column("ID", style="dim", no_wrap=True)
    table.add_column("Modified", style="dim", no_wrap=True)
    table.add_column("Size", justify="right", style="bold green", no_wrap=True)

    for idx, model in enumerate(models, start=1):
        row: list[Text | str] = []
        if is_selectable and selected_indices is not None:
            row.append(str(idx))
            row.append(
                Text("[x]", style="bold green")
                if idx in selected_indices
                else Text("[ ]", style="dim")
            )
        row.append(Text(model.name))
        row.append(Text(model.model_id))
        row.append(Text(model.modified or "-"))
        row.append(Text(format_size(model.size_bytes), style="bold green"))
        table.add_row(*row)
    return table


def show_ollama_models(models: Sequence[OllamaModel], console: Console | None = None) -> None:
    """Render installed Ollama models and total disk usage."""
    active_console = console or get_console()
    if not models:
        active_console.print(
            Panel(
                Text("No local Ollama models installed (0 models, 0 B).", style="green"),
                title="Ollama Models",
                border_style="green",
                box=box.ROUNDED,
                expand=False,
            )
        )
        return
    active_console.print(build_ollama_table(models))
    total = sum(m.size_bytes for m in models)
    summary = Text()
    summary.append("Models found: ", style="bold")
    summary.append(f"{len(models)}", style="bold cyan")
    summary.append("   |   ", style="dim")
    summary.append("Total disk usage: ", style="bold")
    summary.append(format_size(total), style="bold green")
    active_console.print(
        Panel(summary, title="Ollama Summary", border_style="cyan", box=box.ROUNDED, expand=False)
    )


def select_ollama_interactive(
    models: Sequence[OllamaModel],
    console: Console | None = None,
) -> list[OllamaModel]:
    """Interactively select local Ollama models to remove via `ollama rm`."""
    active_console = console or get_console()
    ordered = list(models)
    if not ordered:
        return []
    total = len(ordered)
    selected_indices: set[int] = set()

    while True:
        active_console.print(build_ollama_table(ordered, selected_indices=selected_indices))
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
                "Commands: numbers/ranges (e.g. 1,3-5) to toggle | 'all' | 'none' | 'done' | 'q'",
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


def confirm_ollama_removal(
    selected: Sequence[OllamaModel],
    console: Console | None = None,
) -> bool:
    """Confirm removal of selected Ollama models via `ollama rm`."""
    active_console = console or get_console()
    total = sum(m.size_bytes for m in selected)
    active_console.print(
        Text.assemble(
            ("Remove ", "bold yellow"),
            (f"{len(selected)}", "bold red"),
            (" Ollama model(s) via `ollama rm` (", "bold yellow"),
            (format_size(total), "bold red"),
            (")?", "bold yellow"),
        )
    )
    try:
        return Confirm.ask("Confirm Ollama model removal", console=active_console, default=False)
    except (EOFError, KeyboardInterrupt):
        return False


def format_ollama_models_json(models: Sequence[OllamaModel]) -> str:
    """Serialize local Ollama models to JSON."""
    total = sum(m.size_bytes for m in models)
    payload: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "count": len(models),
        "total_bytes": total,
        "total_human": format_size(total),
        "models": [
            {
                "name": m.name,
                "model_id": m.model_id,
                "size_bytes": m.size_bytes,
                "size_human": format_size(m.size_bytes),
                "modified": m.modified,
            }
            for m in models
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def build_hf_table(
    repos: Sequence[HuggingFaceRepoItem],
    selected_indices: set[int] | None = None,
) -> Table:
    """Build a Rich Table displaying cached HuggingFace Hub models/datasets/spaces."""
    is_selectable = selected_indices is not None
    table = Table(
        title="Select HuggingFace Cached Repos" if is_selectable else "HuggingFace Hub Cache",
        box=box.ROUNDED,
        header_style="bold white",
        border_style="bright_black",
        expand=False,
    )
    if is_selectable:
        table.add_column("#", justify="right", style="dim", no_wrap=True)
        table.add_column("Selected", justify="center", no_wrap=True)
    table.add_column("Repo ID", style="bold magenta", overflow="fold")
    table.add_column("Type", style="cyan", no_wrap=True)
    table.add_column("Age", justify="right", no_wrap=True)
    table.add_column("Size", justify="right", style="bold green", no_wrap=True)

    now = datetime.now(tz=timezone.utc)
    for idx, repo in enumerate(repos, start=1):
        row: list[Text | str] = []
        if is_selectable and selected_indices is not None:
            row.append(str(idx))
            row.append(
                Text("[x]", style="bold green")
                if idx in selected_indices
                else Text("[ ]", style="dim")
            )
        row.append(Text(repo.repo_id))
        row.append(Text(repo.repo_type))
        row.append(
            Text(format_age(repo.modified_time, now=now), style=_get_age_style(repo.modified_time, now))
        )
        row.append(Text(format_size(repo.size_bytes), style="bold green"))
        table.add_row(*row)
    return table


def show_hf_repos(repos: Sequence[HuggingFaceRepoItem], console: Console | None = None) -> None:
    """Render cached HuggingFace Hub repos and total size."""
    active_console = console or get_console()
    if not repos:
        active_console.print(
            Panel(
                Text("No cached HuggingFace Hub repositories found (0 repos, 0 B).", style="green"),
                title="HuggingFace Hub Cache",
                border_style="green",
                box=box.ROUNDED,
                expand=False,
            )
        )
        return
    active_console.print(build_hf_table(repos))
    total = sum(r.size_bytes for r in repos)
    summary = Text()
    summary.append("Repos found: ", style="bold")
    summary.append(f"{len(repos)}", style="bold cyan")
    summary.append("   |   ", style="dim")
    summary.append("Total reclaimable: ", style="bold")
    summary.append(format_size(total), style="bold green")
    active_console.print(
        Panel(summary, title="HuggingFace Cache Summary", border_style="cyan", box=box.ROUNDED, expand=False)
    )


def select_hf_interactive(
    repos: Sequence[HuggingFaceRepoItem],
    console: Console | None = None,
) -> list[HuggingFaceRepoItem]:
    """Interactively select cached HuggingFace repos to clean."""
    active_console = console or get_console()
    ordered = list(repos)
    if not ordered:
        return []
    total = len(ordered)
    selected_indices: set[int] = set()

    while True:
        active_console.print(build_hf_table(ordered, selected_indices=selected_indices))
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
                "Commands: numbers/ranges (e.g. 1,3-5) to toggle | 'all' | 'none' | 'done' | 'q'",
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


def confirm_hf_clean(
    selected: Sequence[HuggingFaceRepoItem],
    console: Console | None = None,
    *,
    use_trash: bool = False,
) -> bool:
    """Confirm cleanup of selected HuggingFace cached repositories."""
    active_console = console or get_console()
    total = sum(r.size_bytes for r in selected)
    verb = "move to Trash" if use_trash else "delete"
    active_console.print(
        Text.assemble(
            (f"Are you sure you want to {verb} ", "bold yellow"),
            (f"{len(selected)}", "bold red"),
            (" HuggingFace repo(s) (", "bold yellow"),
            (format_size(total), "bold red"),
            (")?", "bold yellow"),
        )
    )
    try:
        return Confirm.ask("Confirm HuggingFace cleanup", console=active_console, default=False)
    except (EOFError, KeyboardInterrupt):
        return False


def format_hf_repos_json(repos: Sequence[HuggingFaceRepoItem]) -> str:
    """Serialize cached HuggingFace Hub repositories to JSON."""
    total = sum(r.size_bytes for r in repos)
    payload: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "count": len(repos),
        "total_reclaimable_bytes": total,
        "total_reclaimable_human": format_size(total),
        "repos": [
            {
                "repo_id": r.repo_id,
                "repo_type": r.repo_type,
                "path": str(r.path),
                "size_bytes": r.size_bytes,
                "size_human": format_size(r.size_bytes),
                "modified_time": r.modified_time.isoformat(),
            }
            for r in repos
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


# ---- Doctor & CI Check UI ----


def show_doctor_report(
    checks: Sequence[DoctorCheck],
    console: Console | None = None,
) -> None:
    """Render environment and safety diagnostic results for `devsweep doctor`."""
    active_console = console or get_console()
    table = Table(
        title="DevSweep Environment Doctor",
        box=box.ROUNDED,
        header_style="bold white",
        border_style="bright_black",
        expand=False,
    )
    table.add_column("Check", style="bold")
    table.add_column("Status", justify="center", no_wrap=True)
    table.add_column("Details", overflow="fold")

    status_map = {
        "ok": ("OK", "bold green"),
        "warn": ("WARN", "bold yellow"),
        "info": ("INFO", "cyan"),
    }
    for chk in checks:
        label, style = status_map.get(chk.status, (chk.status.upper(), "white"))
        table.add_row(Text(chk.name), Text(label, style=style), Text(chk.detail))

    active_console.print(table)


def format_doctor_json(checks: Sequence[DoctorCheck]) -> str:
    """Serialize `devsweep doctor` diagnostic checks to JSON."""
    payload: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "healthy": all(c.status != "warn" for c in checks),
        "checks": [
            {"name": c.name, "status": c.status, "detail": c.detail}
            for c in checks
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def show_check_result(
    *,
    total_bytes: int,
    threshold_bytes: int,
    count: int,
    exceeded: bool,
    console: Console | None = None,
) -> None:
    """Render threshold check summary for `devsweep check`."""
    active_console = console or get_console()
    status_label = "EXCEEDED" if exceeded else "PASS"
    border = "red" if exceeded else "green"
    body = Text()
    body.append("Status:            ", style="bold")
    body.append(f"{status_label}\n", style="bold red" if exceeded else "bold green")
    body.append("Folders found:     ", style="bold")
    body.append(f"{count}\n", style="bold cyan")
    body.append("Total reclaimable: ", style="bold")
    body.append(f"{format_size(total_bytes)}\n", style="bold yellow" if exceeded else "bold green")
    body.append("Threshold:         ", style="bold")
    body.append(format_size(threshold_bytes), style="dim")

    active_console.print(
        Panel(body, title="DevSweep Disk Check", border_style=border, box=box.ROUNDED, expand=False)
    )


def format_check_json(
    *,
    total_bytes: int,
    threshold_bytes: int,
    count: int,
    exceeded: bool,
    targets: Sequence[Path],
) -> str:
    """Serialize `devsweep check` results to JSON."""
    payload: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "status": "exceeded" if exceeded else "ok",
        "exceeded": exceeded,
        "count": count,
        "total_reclaimable_bytes": total_bytes,
        "total_reclaimable_human": format_size(total_bytes),
        "threshold_bytes": threshold_bytes,
        "threshold_human": format_size(threshold_bytes),
        "targets": [str(t) for t in targets],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)
