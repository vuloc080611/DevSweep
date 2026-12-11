"""Command-line interface for DevSweep."""

import os
import shutil
import sys
from datetime import timedelta
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.text import Text

from devsweep import __version__
from devsweep.caches import clean_global_caches, parse_cache_categories, scan_global_caches
from devsweep.cleaner import delete_folders
from devsweep.config import get_user_config_path, load_config, write_default_config
from devsweep.display import (
    build_docker_summary_panel,
    build_summary_panel,
    confirm_deletion,
    confirm_docker_deletion,
    confirm_global_clean,
    deletion_progress,
    docker_clean_progress,
    format_audit_json,
    format_docker_results_json,
    format_global_caches_json,
    format_scan_results_json,
    format_stats_json,
    get_console,
    get_icon,
    global_clean_progress,
    multi_path_scan_progress,
    scanning_spinner,
    select_docker_interactive,
    select_folders_interactive,
    select_global_caches_interactive,
    show_audit_dashboard,
    show_delete_summary,
    show_docker_clean_summary,
    show_docker_results,
    show_dry_run_banner,
    show_error,
    show_global_caches,
    show_global_clean_summary,
    show_protected_named_volumes_notice,
    show_scan_results,
    show_skipped_tracked_notice,
    show_smart_home_notice,
    show_stats_panel,
    sort_scan_results,
)
from devsweep.docker import (
    check_docker_available,
    clean_docker_resources,
    parse_docker_types,
    scan_docker_resources,
    scan_docker_resources_detailed,
)
from devsweep.models import ScanResult
from devsweep.scanner import (
    expand_scan_roots,
    filter_by_max_size,
    filter_by_min_age,
    filter_by_min_size,
    filter_out_folder_types,
    parse_folder_types,
    scan_paths,
)
from devsweep.stats import load_history, record_sweep, reset_history, summarize_history
from devsweep.tui import is_interactive_tty, run_tui_selector
from devsweep.utils import parse_duration, parse_size, resolve_user_path

_VALID_SORTS = frozenset({"size", "age", "path"})

app = typer.Typer(
    name="devsweep",
    help=(
        "Scan and safely clean developer build artifacts, global package & AI caches, "
        "and unused Docker resources."
    ),
    epilog=(
        "Examples:\n\n"
        "  devsweep audit ~\n\n"
        "  devsweep scan . --older-than 30d\n\n"
        "  devsweep clean ./projects --trash --interactive\n\n"
        "  devsweep global scan --category ai\n\n"
        "  devsweep docker scan\n\n"
        "  devsweep stats"
    ),
    no_args_is_help=True,
)
docker_app = typer.Typer(
    name="docker",
    help="Scan and safely clean unused Docker images, containers, anonymous volumes, and build cache.",
    epilog=(
        "Examples:\n\n"
        "  devsweep docker scan\n\n"
        "  devsweep docker scan --type image --type build_cache\n\n"
        "  devsweep docker clean --dry-run\n\n"
        "  devsweep docker clean --interactive"
    ),
    no_args_is_help=True,
)
global_app = typer.Typer(
    name="global",
    help="Scan and safely clean global package manager, browser, IDE, and AI/ML caches.",
    epilog=(
        "Examples:\n\n"
        "  devsweep global scan\n\n"
        "  devsweep global scan --category ai\n\n"
        "  devsweep global clean --interactive --trash\n\n"
        "  devsweep global clean --category packages --dry-run"
    ),
    no_args_is_help=True,
)
config_app = typer.Typer(
    name="config",
    help="Inspect or generate a `devsweep.toml` configuration file.",
    epilog="Examples:\n\n  devsweep config show\n\n  devsweep config init\n\n  devsweep config init --global",
    no_args_is_help=True,
)
app.add_typer(docker_app, name="docker")
app.add_typer(global_app, name="global")
app.add_typer(config_app, name="config")


def _emit_json_payload(payload: str, output: Path | None, console: Console) -> None:
    """Write JSON payload to `--output` file if given, otherwise echo to stdout."""
    if output is not None:
        target = output.expanduser()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(payload + "\n", encoding="utf-8")
        except OSError as exc:
            show_error(
                f"Failed to write JSON report to {output}: {exc}",
                console=console,
                hint="Verify the destination directory is writable.",
            )
            raise typer.Exit(code=1) from exc
        return
    typer.echo(payload)


def _print_version(console: Console) -> None:
    prefix = get_icon("sweep", console)
    text = Text(f"{prefix} DevSweep ")
    text.append(f"v{__version__}", style="bold cyan")
    console.print(text)


def _version_callback(value: bool) -> None:
    if value:
        no_color = "--no-color" in sys.argv
        _print_version(get_console(no_color=no_color))
        raise typer.Exit()


def _resolve_console(ctx: typer.Context, no_color: bool = False) -> Console:
    root_no_color = bool(ctx.obj.get("no_color", False)) if ctx.obj else False
    return get_console(no_color=no_color or root_no_color)


def _run_scan(
    paths: list[Path] | None,
    max_depth: int | None,
    exclude: list[str] | None,
    ignore_file: Path | None,
    console: Console,
    *,
    folder_types: list[str] | None = None,
    exclude_types: list[str] | None = None,
    min_size: str | None = None,
    max_size: str | None = None,
    older_than: str | None = None,
    sort_by: str | None = None,
    top: int | None = None,
    strict_markers: bool | None = None,
    include_tracked: bool | None = None,
    quiet: bool = False,
) -> tuple[list[Path], Path | None, list[ScanResult], str, list[Path]]:
    """Validate targets, apply config defaults & filters, and return scan results."""
    cfg = load_config()
    eff_max_depth = max_depth if max_depth is not None else cfg.max_depth
    eff_exclude = list(cfg.exclude) + list(exclude or ())
    eff_min_size = min_size if min_size is not None else cfg.min_size
    eff_older_than = older_than if older_than is not None else cfg.older_than
    eff_sort = (sort_by if sort_by is not None else cfg.sort).lower().strip()
    eff_strict_markers = strict_markers if strict_markers is not None else cfg.strict_markers
    eff_include_tracked = include_tracked if include_tracked is not None else cfg.include_tracked

    if eff_sort not in _VALID_SORTS:
        show_error(
            f"Unknown sort mode: {eff_sort!r}.",
            console=console,
            hint="Use --sort size, --sort age, or --sort path.",
        )
        raise typer.Exit(code=1)

    raw_paths = paths if paths else [Path(".")]
    home_norm = os.path.normcase(str(Path.home().expanduser().resolve()))

    try:
        parsed_types = parse_folder_types(folder_types)
        parsed_exclude_types = parse_folder_types(exclude_types)
    except ValueError as exc:
        show_error(
            str(exc),
            console=console,
            hint="Use repeatable --type / --exclude-type values such as: node_modules, venv, pycache.",
        )
        raise typer.Exit(code=1) from exc

    min_size_bytes: int | None = None
    if eff_min_size is not None:
        try:
            min_size_bytes = parse_size(eff_min_size)
        except ValueError as exc:
            show_error(
                str(exc),
                console=console,
                hint="Use a number with an optional unit, for example: --min-size 50MB or --min-size 1GB.",
            )
            raise typer.Exit(code=1) from exc

    max_size_bytes: int | None = None
    if max_size is not None:
        try:
            max_size_bytes = parse_size(max_size)
        except ValueError as exc:
            show_error(
                str(exc),
                console=console,
                hint="Use a number with an optional unit, for example: --max-size 500MB or --max-size 1GB.",
            )
            raise typer.Exit(code=1) from exc

    if (
        min_size_bytes is not None
        and max_size_bytes is not None
        and min_size_bytes > max_size_bytes
    ):
        show_error(
            "--min-size cannot be greater than --max-size.",
            console=console,
            hint="Provide a range where the minimum is smaller than the maximum, e.g. --min-size 50MB --max-size 500MB.",
        )
        raise typer.Exit(code=1)

    min_age: timedelta | None = None
    if eff_older_than is not None:
        try:
            min_age = parse_duration(eff_older_than)
        except ValueError as exc:
            show_error(
                str(exc),
                console=console,
                hint="Use a number with a time unit, for example: --older-than 30d, 2w, 3m, or 1y.",
            )
            raise typer.Exit(code=1) from exc

    if ignore_file is not None:
        resolved_ignore = ignore_file.expanduser()
        if not resolved_ignore.exists():
            show_error(
                f"Ignore file does not exist: {ignore_file}",
                console=console,
                hint="Verify the path passed to --ignore-file or create a .devsweepignore file.",
            )
            raise typer.Exit(code=1)
        if resolved_ignore.is_dir():
            show_error(
                f"Ignore file path is a directory: {ignore_file}",
                console=console,
                hint="Pass a file path (for example: --ignore-file .devsweepignore).",
            )
            raise typer.Exit(code=1)

    try:
        expanded_roots, used_common_home = expand_scan_roots(raw_paths, smart_home=True)
    except (FileNotFoundError, NotADirectoryError) as exc:
        show_error(
            str(exc),
            console=console,
            hint="Verify that all target paths exist and are directories.",
        )
        raise typer.Exit(code=1) from exc

    requested_home = any(
        os.path.normcase(str(resolve_user_path(p))) == home_norm for p in raw_paths
    )
    skipped_tracked: list[Path] = []
    if quiet:
        results = scan_paths(
            raw_paths,
            max_depth=eff_max_depth,
            exclude_patterns=eff_exclude,
            ignore_file=ignore_file,
            smart_home=True,
            folder_types=parsed_types,
            strict_markers=eff_strict_markers,
            skip_git_tracked=not eff_include_tracked,
            skipped_tracked=skipped_tracked,
        )
    else:
        if requested_home:
            show_smart_home_notice(expanded_roots, used_common_home, console=console)

        if len(expanded_roots) > 1:
            with multi_path_scan_progress(len(expanded_roots), console) as on_root_progress:
                results = scan_paths(
                    raw_paths,
                    max_depth=eff_max_depth,
                    exclude_patterns=eff_exclude,
                    ignore_file=ignore_file,
                    smart_home=True,
                    on_root_progress=on_root_progress,
                    folder_types=parsed_types,
                    strict_markers=eff_strict_markers,
                    skip_git_tracked=not eff_include_tracked,
                    skipped_tracked=skipped_tracked,
                )
        else:
            label = expanded_roots[0].name or str(expanded_roots[0])
            with scanning_spinner(console, message=f"Scanning {label}..."):
                results = scan_paths(
                    raw_paths,
                    max_depth=eff_max_depth,
                    exclude_patterns=eff_exclude,
                    ignore_file=ignore_file,
                    smart_home=True,
                    folder_types=parsed_types,
                    strict_markers=eff_strict_markers,
                    skip_git_tracked=not eff_include_tracked,
                    skipped_tracked=skipped_tracked,
                )

    results = filter_out_folder_types(results, parsed_exclude_types)
    results = filter_by_min_size(results, min_size_bytes)
    results = filter_by_max_size(results, max_size_bytes)
    results = filter_by_min_age(results, min_age)
    results = sort_scan_results(results, sort_by=eff_sort)
    if top is not None and top > 0:
        results = results[:top]

    single_base = expanded_roots[0] if len(expanded_roots) == 1 else None
    return expanded_roots, single_base, results, eff_sort, skipped_tracked


@app.callback()
def main(
    ctx: typer.Context,
    show_version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            callback=_version_callback,
            is_eager=True,
            help="Show DevSweep version and exit.",
        ),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """DevSweep CLI entrypoint."""
    _ = show_version
    ctx.ensure_object(dict)
    ctx.obj["no_color"] = no_color


@app.command(
    epilog="Example:\n\n  devsweep version",
)
def version(
    ctx: typer.Context,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Display the installed DevSweep version."""
    active_console = _resolve_console(ctx, no_color=no_color)
    _print_version(active_console)


@app.command(
    epilog=(
        "Examples:\n\n"
        "  devsweep scan .\n\n"
        "  devsweep scan ~/projects --older-than 30d --sort age\n\n"
        "  devsweep scan ./workspace --type node_modules --min-size 50MB --top 10\n\n"
        "  devsweep scan ./workspace --json\n\n"
        "  devsweep scan ./workspace --json --output report.json"
    )
)
def scan(
    ctx: typer.Context,
    paths: Annotated[
        list[Path] | None,
        typer.Argument(help="One or more directory paths to scan."),
    ] = None,
    max_depth: Annotated[
        int | None,
        typer.Option("--max-depth", "-d", min=0, help="Maximum directory depth to scan."),
    ] = None,
    exclude: Annotated[
        list[str] | None,
        typer.Option(
            "--exclude",
            "-e",
            help="Directory name or glob pattern to exclude (can be repeated).",
        ),
    ] = None,
    folder_types: Annotated[
        list[str] | None,
        typer.Option(
            "--type",
            "-t",
            help="Only include specific artifact types (repeatable or comma-separated).",
        ),
    ] = None,
    exclude_types: Annotated[
        list[str] | None,
        typer.Option(
            "--exclude-type",
            "-X",
            help="Exclude specific artifact types (repeatable or comma-separated, e.g. -X venv).",
        ),
    ] = None,
    min_size: Annotated[
        str | None,
        typer.Option("--min-size", help="Only include folders at least this large (e.g. 50MB, 1GB)."),
    ] = None,
    max_size: Annotated[
        str | None,
        typer.Option("--max-size", help="Only include folders no larger than this size (e.g. 500MB)."),
    ] = None,
    older_than: Annotated[
        str | None,
        typer.Option(
            "--older-than",
            "--older",
            help="Only include projects untouched for at least this duration (e.g. 30d, 2w, 3m).",
        ),
    ] = None,
    sort_by: Annotated[
        str | None,
        typer.Option("--sort", help="Sort results by: size (default), age, or path."),
    ] = None,
    top: Annotated[
        int | None,
        typer.Option("--top", "--limit", min=1, help="Show only the top N results."),
    ] = None,
    strict_markers: Annotated[
        bool | None,
        typer.Option(
            "--strict-markers",
            help="Require sibling project manifests (Cargo.toml, package.json, etc.) for build/dist/target.",
        ),
    ] = None,
    include_tracked: Annotated[
        bool | None,
        typer.Option(
            "--include-tracked",
            help="Include git-tracked build/dist/target folders (skipped by default for safety).",
        ),
    ] = None,
    ignore_file: Annotated[
        Path | None,
        typer.Option(
            "--ignore-file",
            help="Path to a custom gitignore-style ignore file (overrides .devsweepignore).",
        ),
    ] = None,
    summary_only: Annotated[
        bool,
        typer.Option(
            "--summary-only",
            "-s",
            help="Show only the compact summary panel without listing every folder.",
        ),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", "-n", help="Preview cleanable folders without deleting anything."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Output scan results as machine-readable JSON."),
    ] = False,
    output_file: Annotated[
        Path | None,
        typer.Option(
            "--output",
            "-o",
            help="Write the --json report to this file instead of standard output.",
        ),
    ] = None,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Scan one or more directories and display cleanable folders."""
    active_console = _resolve_console(ctx, no_color=no_color)
    if output_file is not None and not json_output:
        typer.echo("Error: --output needs --json, so the report is machine-readable.", err=True)
        raise typer.Exit(code=2)
    if dry_run and not json_output:
        show_dry_run_banner(active_console)

    expanded_roots, single_base, results, eff_sort, skipped_tracked = _run_scan(
        paths=paths,
        max_depth=max_depth,
        exclude=exclude,
        ignore_file=ignore_file,
        console=active_console,
        folder_types=folder_types,
        exclude_types=exclude_types,
        min_size=min_size,
        max_size=max_size,
        older_than=older_than,
        sort_by=sort_by,
        top=top,
        strict_markers=strict_markers,
        include_tracked=include_tracked,
        quiet=json_output,
    )
    if json_output:
        payload = format_scan_results_json(results, targets=expanded_roots, sort_by=eff_sort)
        if output_file is None:
            typer.echo(payload)
            return
        try:
            output_file.parent.mkdir(parents=True, exist_ok=True)
            output_file.write_text(payload + "\n", encoding="utf-8")
        except OSError as exc:
            typer.echo(f"Error: could not write {output_file}: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        typer.echo(f"Report written to {output_file}", err=True)
        return

    if skipped_tracked:
        show_skipped_tracked_notice(skipped_tracked, console=active_console)

    show_scan_results(
        results,
        console=active_console,
        base_path=single_base,
        base_paths=expanded_roots,
        sort_by=eff_sort,
        summary_only=summary_only,
    )


@app.command(
    epilog=(
        "Examples:\n\n"
        "  devsweep clean . --dry-run\n\n"
        "  devsweep clean ./projects --trash --older-than 30d --interactive\n\n"
        "  devsweep clean ./workspace --type node_modules --yes"
    )
)
def clean(
    ctx: typer.Context,
    paths: Annotated[
        list[Path] | None,
        typer.Argument(help="One or more directory paths to scan and clean."),
    ] = None,
    max_depth: Annotated[
        int | None,
        typer.Option("--max-depth", "-d", min=0, help="Maximum directory depth to scan."),
    ] = None,
    exclude: Annotated[
        list[str] | None,
        typer.Option("--exclude", "-e", help="Directory name or glob pattern to exclude."),
    ] = None,
    folder_types: Annotated[
        list[str] | None,
        typer.Option("--type", "-t", help="Only clean specific artifact types."),
    ] = None,
    exclude_types: Annotated[
        list[str] | None,
        typer.Option("--exclude-type", "-X", help="Exclude specific artifact types (e.g. -X venv)."),
    ] = None,
    min_size: Annotated[
        str | None,
        typer.Option("--min-size", help="Only include folders at least this large (e.g. 50MB)."),
    ] = None,
    max_size: Annotated[
        str | None,
        typer.Option("--max-size", help="Only include folders no larger than this size (e.g. 500MB)."),
    ] = None,
    older_than: Annotated[
        str | None,
        typer.Option(
            "--older-than",
            "--older",
            help="Only clean projects untouched for at least this duration (e.g. 30d, 3m).",
        ),
    ] = None,
    sort_by: Annotated[
        str | None,
        typer.Option("--sort", help="Sort results by: size (default), age, or path."),
    ] = None,
    top: Annotated[
        int | None,
        typer.Option("--top", "--limit", min=1, help="Clean only the top N results."),
    ] = None,
    strict_markers: Annotated[
        bool | None,
        typer.Option("--strict-markers", help="Require project manifest markers for build/dist/target."),
    ] = None,
    include_tracked: Annotated[
        bool | None,
        typer.Option("--include-tracked", help="Include git-tracked build/dist/target folders."),
    ] = None,
    ignore_file: Annotated[
        Path | None,
        typer.Option("--ignore-file", help="Path to a custom gitignore-style ignore file."),
    ] = None,
    trash: Annotated[
        bool | None,
        typer.Option(
            "--trash/--permanent",
            "-T",
            help="Move cleaned folders to the OS Recycle Bin / Trash instead of permanent deletion.",
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", "-n", help="Show what would be deleted without removing files."),
    ] = False,
    interactive: Annotated[
        bool,
        typer.Option("--interactive", "-i", help="Interactively choose folders to clean."),
    ] = False,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Skip confirmation prompt before deletion."),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Scan and safely clean developer artifacts across one or more paths."""
    active_console = _resolve_console(ctx, no_color=no_color)
    cfg = load_config()
    use_trash = trash if trash is not None else cfg.trash

    if dry_run:
        show_dry_run_banner(active_console)

    expanded_roots, single_base, results, eff_sort, skipped_tracked = _run_scan(
        paths=paths,
        max_depth=max_depth,
        exclude=exclude,
        ignore_file=ignore_file,
        console=active_console,
        folder_types=folder_types,
        exclude_types=exclude_types,
        min_size=min_size,
        max_size=max_size,
        older_than=older_than,
        sort_by=sort_by,
        top=top,
        strict_markers=strict_markers,
        include_tracked=include_tracked,
    )

    if skipped_tracked:
        show_skipped_tracked_notice(skipped_tracked, console=active_console)

    if not results:
        show_scan_results(
            [],
            console=active_console,
            base_path=single_base,
            base_paths=expanded_roots,
            sort_by=eff_sort,
        )
        return

    if interactive:
        if is_interactive_tty():
            selected, use_trash = run_tui_selector(
                results,
                console=active_console,
                base_path=single_base,
                sort_by=eff_sort,
                use_trash=use_trash,
            )
        else:
            selected = select_folders_interactive(
                results, console=active_console, base_path=single_base, sort_by=eff_sort
            )
        if not selected:
            active_console.print(Text("No folders selected. Nothing to clean.", style="yellow"))
            return
    else:
        selected = sort_scan_results(results, sort_by=eff_sort)
        show_scan_results(
            selected,
            console=active_console,
            base_path=single_base,
            base_paths=expanded_roots,
            sort_by=eff_sort,
        )

    if dry_run:
        if interactive:
            active_console.print(
                build_summary_panel(
                    selected,
                    base_path=single_base,
                    base_paths=expanded_roots,
                    title="Dry-Run Selection Summary",
                )
            )
        return

    if not yes and not confirm_deletion(selected, console=active_console, use_trash=use_trash):
        active_console.print(Text("Cleanup cancelled.", style="yellow"))
        return

    target_paths = [item.path for item in selected]
    size_map = {item.path: item.size_bytes for item in selected}

    with deletion_progress(len(target_paths), active_console, use_trash=use_trash) as on_progress:
        delete_result = delete_folders(
            target_paths,
            allowed_roots=expanded_roots,
            sizes=size_map,
            require_cleanable=True,
            use_trash=use_trash,
            on_progress=on_progress,
        )

    record_sweep(
        command="clean",
        items_cleaned=delete_result.deleted_count,
        freed_bytes=delete_result.freed_bytes,
        used_trash=use_trash,
    )
    show_delete_summary(delete_result, console=active_console, base_path=single_base)
    if delete_result.has_errors:
        raise typer.Exit(code=1)


# ---- Docker Commands ----


def _ensure_docker_available(console: Console) -> None:
    available, reason = check_docker_available()
    if not available:
        show_error(
            reason or "Docker is unavailable.",
            console=console,
            hint="Install Docker or start Docker Desktop, then retry `devsweep docker scan`.",
        )
        raise typer.Exit(code=1)


@docker_app.command(
    "scan",
    epilog=(
        "Examples:\n\n"
        "  devsweep docker scan\n\n"
        "  devsweep docker scan --type image --type build_cache\n\n"
        "  devsweep docker scan --include-named-volumes\n\n"
        "  devsweep docker scan --json"
    ),
)
def docker_scan(
    ctx: typer.Context,
    resource_types: Annotated[
        list[str] | None,
        typer.Option(
            "--type",
            "-t",
            help="Filter Docker resource types: image, container, volume, build_cache.",
        ),
    ] = None,
    include_named_volumes: Annotated[
        bool | None,
        typer.Option(
            "--include-named-volumes",
            help="Include unattached named volumes (excluded by default to protect DB data).",
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", "-n", help="Preview unused Docker resources without removing anything."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Output unused Docker resources as machine-readable JSON."),
    ] = False,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write `--json` output to a file path."),
    ] = None,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """List unused Docker dangling images, stopped containers, anonymous volumes, and build cache."""
    active_console = _resolve_console(ctx, no_color=no_color)
    if output is not None and not json_output:
        show_error(
            "--output requires --json.",
            console=active_console,
            hint="Pass --json alongside --output, e.g. devsweep docker scan --json --output docker.json.",
        )
        raise typer.Exit(code=1)
    cfg = load_config()
    eff_include_named = (
        include_named_volumes if include_named_volumes is not None else cfg.include_named_volumes
    )

    try:
        parsed_types = parse_docker_types(resource_types)
    except ValueError as exc:
        show_error(
            str(exc),
            console=active_console,
            hint="Use --type with: image, container, volume, build_cache.",
        )
        raise typer.Exit(code=1) from exc

    if dry_run and not json_output:
        show_dry_run_banner(active_console)

    _ensure_docker_available(active_console)

    use_legacy_call = not eff_include_named and parsed_types is None
    protected_named: list[str] = []
    if json_output:
        if use_legacy_call:
            resources = scan_docker_resources()
        else:
            resources, protected_named = scan_docker_resources_detailed(
                include_named_volumes=eff_include_named,
                resource_types=parsed_types,
            )
        _emit_json_payload(
            format_docker_results_json(resources, protected_named_volumes=protected_named),
            output,
            active_console,
        )
        return

    with scanning_spinner(active_console, message="Scanning Docker resources..."):
        if use_legacy_call:
            resources = scan_docker_resources()
        else:
            resources, protected_named = scan_docker_resources_detailed(
                include_named_volumes=eff_include_named,
                resource_types=parsed_types,
            )

    if protected_named:
        show_protected_named_volumes_notice(protected_named, console=active_console)
    show_docker_results(resources, console=active_console)


@docker_app.command(
    "clean",
    epilog=(
        "Examples:\n\n"
        "  devsweep docker clean --dry-run\n\n"
        "  devsweep docker clean --type build_cache --yes\n\n"
        "  devsweep docker clean --interactive"
    ),
)
def docker_clean(
    ctx: typer.Context,
    resource_types: Annotated[
        list[str] | None,
        typer.Option(
            "--type",
            "-t",
            help="Filter Docker resource types: image, container, volume, build_cache.",
        ),
    ] = None,
    include_named_volumes: Annotated[
        bool | None,
        typer.Option(
            "--include-named-volumes",
            help="Include unattached named volumes (DANGER: may contain database data).",
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", "-n", help="Show Docker resources that would be removed."),
    ] = False,
    interactive: Annotated[
        bool,
        typer.Option("--interactive", "-i", help="Interactively select Docker resources to remove."),
    ] = False,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Skip confirmation prompt before removal."),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Safely remove unused Docker resources (protects running containers & named volumes)."""
    active_console = _resolve_console(ctx, no_color=no_color)
    cfg = load_config()
    eff_include_named = (
        include_named_volumes if include_named_volumes is not None else cfg.include_named_volumes
    )

    try:
        parsed_types = parse_docker_types(resource_types)
    except ValueError as exc:
        show_error(
            str(exc),
            console=active_console,
            hint="Use --type with: image, container, volume, build_cache.",
        )
        raise typer.Exit(code=1) from exc

    if dry_run:
        show_dry_run_banner(active_console)

    _ensure_docker_available(active_console)

    use_legacy_call = not eff_include_named and parsed_types is None
    protected_named: list[str] = []
    with scanning_spinner(active_console, message="Scanning Docker resources..."):
        if use_legacy_call:
            resources = scan_docker_resources()
        else:
            resources, protected_named = scan_docker_resources_detailed(
                include_named_volumes=eff_include_named,
                resource_types=parsed_types,
            )

    if protected_named:
        show_protected_named_volumes_notice(protected_named, console=active_console)

    if not resources:
        show_docker_results([], console=active_console)
        return

    if interactive:
        selected = select_docker_interactive(resources, console=active_console)
        if not selected:
            active_console.print(
                Text("No Docker resources selected. Nothing to clean.", style="yellow")
            )
            return
    else:
        selected = resources
        show_docker_results(selected, console=active_console)

    if dry_run:
        if interactive:
            active_console.print(
                build_docker_summary_panel(selected, title="Dry-Run Docker Selection Summary")
            )
        return

    if not yes and not confirm_docker_deletion(selected, console=active_console):
        active_console.print(Text("Docker cleanup cancelled.", style="yellow"))
        return

    with docker_clean_progress(len(selected), active_console) as on_progress:
        clean_result = clean_docker_resources(selected, dry_run=False, on_progress=on_progress)

    record_sweep(
        command="docker",
        items_cleaned=clean_result.cleaned_count,
        freed_bytes=clean_result.reclaimed_bytes,
        used_trash=False,
    )
    show_docker_clean_summary(clean_result, console=active_console)
    if clean_result.has_errors:
        raise typer.Exit(code=1)


# ---- Global & AI/ML Caches Commands ----


@global_app.command("scan")
def global_scan(
    ctx: typer.Context,
    category: Annotated[
        list[str] | None,
        typer.Option(
            "--category",
            "-c",
            help="Filter cache categories: ai, packages, browser, ide (repeatable).",
        ),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Output discovered global caches as JSON."),
    ] = False,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write `--json` output to a file path."),
    ] = None,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Scan global package manager, browser, IDE, and AI/ML model caches."""
    active_console = _resolve_console(ctx, no_color=no_color)
    if output is not None and not json_output:
        show_error(
            "--output requires --json.",
            console=active_console,
            hint="Pass --json alongside --output, e.g. devsweep global scan --json --output caches.json.",
        )
        raise typer.Exit(code=1)
    try:
        parsed_cats = parse_cache_categories(category)
    except ValueError as exc:
        show_error(
            str(exc),
            console=active_console,
            hint="Use --category with: ai, packages, browser, ide.",
        )
        raise typer.Exit(code=1) from exc

    if json_output:
        items = scan_global_caches(categories=parsed_cats)
        _emit_json_payload(format_global_caches_json(items), output, active_console)
        return

    with scanning_spinner(active_console, message="Scanning global developer & AI caches..."):
        items = scan_global_caches(categories=parsed_cats)
    show_global_caches(items, console=active_console)


@global_app.command("clean")
def global_clean(
    ctx: typer.Context,
    category: Annotated[
        list[str] | None,
        typer.Option(
            "--category",
            "-c",
            help="Filter cache categories: ai, packages, browser, ide (repeatable).",
        ),
    ] = None,
    trash: Annotated[
        bool | None,
        typer.Option("--trash/--permanent", "-T", help="Move cache directories to OS Trash."),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", "-n", help="Preview global caches without removing anything."),
    ] = False,
    interactive: Annotated[
        bool,
        typer.Option("--interactive", "-i", help="Interactively choose which caches to clean."),
    ] = False,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Skip confirmation prompt."),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Safely clean global developer, browser, IDE, and AI/ML caches."""
    active_console = _resolve_console(ctx, no_color=no_color)
    cfg = load_config()
    use_trash = trash if trash is not None else cfg.trash

    try:
        parsed_cats = parse_cache_categories(category)
    except ValueError as exc:
        show_error(str(exc), console=active_console, hint="Use: ai, packages, browser, ide.")
        raise typer.Exit(code=1) from exc

    if dry_run:
        show_dry_run_banner(active_console)

    with scanning_spinner(active_console, message="Scanning global developer & AI caches..."):
        items = scan_global_caches(categories=parsed_cats)

    if not items:
        show_global_caches([], console=active_console)
        return

    if interactive:
        selected = select_global_caches_interactive(items, console=active_console)
        if not selected:
            active_console.print(Text("No caches selected. Nothing to clean.", style="yellow"))
            return
    else:
        selected = items
        show_global_caches(selected, console=active_console)

    if dry_run:
        return

    if not yes and not confirm_global_clean(selected, console=active_console, use_trash=use_trash):
        active_console.print(Text("Global cache cleanup cancelled.", style="yellow"))
        return

    with global_clean_progress(len(selected), active_console) as on_progress:
        result = clean_global_caches(
            selected,
            dry_run=False,
            use_trash=use_trash,
            on_progress=on_progress,
        )

    record_sweep(
        command="global",
        items_cleaned=result.cleaned_count,
        freed_bytes=result.reclaimed_bytes,
        used_trash=use_trash,
    )
    show_global_clean_summary(result, console=active_console)
    if result.has_errors:
        raise typer.Exit(code=1)


# ---- Unified Audit & Stats Commands ----


@app.command(
    epilog="Examples:\n\n  devsweep audit .\n\n  devsweep audit ~ --json",
)
def audit(
    ctx: typer.Context,
    paths: Annotated[
        list[Path] | None,
        typer.Argument(help="Workspace path(s) to include in the full disk audit."),
    ] = None,
    max_depth: Annotated[
        int | None,
        typer.Option("--max-depth", "-d", min=0, help="Maximum directory depth for workspace scan."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit audit summary as machine-readable JSON."),
    ] = False,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write `--json` audit report to a file path."),
    ] = None,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Run a unified X-Ray audit across project artifacts, global/AI caches, and Docker."""
    active_console = _resolve_console(ctx, no_color=no_color)
    if output is not None and not json_output:
        show_error(
            "--output requires --json.",
            console=active_console,
            hint="Pass --json alongside --output, e.g. devsweep audit ~ --json --output audit.json.",
        )
        raise typer.Exit(code=1)
    expanded_roots, _, project_items, _, _ = _run_scan(
        paths=paths,
        max_depth=max_depth,
        exclude=None,
        ignore_file=None,
        console=active_console,
        quiet=True,
    )

    if json_output:
        global_items = scan_global_caches()
        docker_ok, _ = check_docker_available()
        docker_items = scan_docker_resources() if docker_ok else []
    else:
        with scanning_spinner(
            active_console, message="Auditing workspaces, global/AI caches, and Docker..."
        ):
            global_items = scan_global_caches()
            docker_ok, _ = check_docker_available()
            docker_items = scan_docker_resources() if docker_ok else []

    disk_free: int | None = None
    disk_total: int | None = None
    try:
        usage = shutil.disk_usage(expanded_roots[0] if expanded_roots else Path.home())
        disk_free = usage.free
        disk_total = usage.total
    except OSError:
        pass

    if json_output:
        _emit_json_payload(
            format_audit_json(
                project_items=project_items,
                global_items=global_items,
                docker_items=docker_items,
                docker_available=docker_ok,
                disk_free_bytes=disk_free,
                disk_total_bytes=disk_total,
            ),
            output,
            active_console,
        )
        return

    show_audit_dashboard(
        project_items=project_items,
        global_items=global_items,
        docker_items=docker_items,
        docker_available=docker_ok,
        disk_free_bytes=disk_free,
        disk_total_bytes=disk_total,
        console=active_console,
    )


@app.command(
    epilog="Examples:\n\n  devsweep tui .\n\n  devsweep tui ~/projects --older-than 30d",
)
def tui(
    ctx: typer.Context,
    paths: Annotated[
        list[Path] | None,
        typer.Argument(help="One or more directory paths to open in the interactive TUI."),
    ] = None,
    max_depth: Annotated[
        int | None,
        typer.Option("--max-depth", "-d", min=0, help="Maximum directory depth to scan."),
    ] = None,
    exclude: Annotated[
        list[str] | None,
        typer.Option("--exclude", "-e", help="Directory name or glob pattern to exclude."),
    ] = None,
    folder_types: Annotated[
        list[str] | None,
        typer.Option("--type", "-t", help="Only include specific artifact types."),
    ] = None,
    min_size: Annotated[
        str | None,
        typer.Option("--min-size", help="Only include folders at least this large (e.g. 50MB)."),
    ] = None,
    older_than: Annotated[
        str | None,
        typer.Option("--older-than", "--older", help="Only include stale projects (e.g. 30d)."),
    ] = None,
    sort_by: Annotated[
        str | None,
        typer.Option("--sort", help="Initial sort mode: size, age, or path."),
    ] = None,
    trash: Annotated[
        bool,
        typer.Option(
            "--trash/--permanent",
            "-T",
            help="Default deletion mode in TUI (Trash by default; toggle live with 't').",
        ),
    ] = True,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", "-n", help="Preview selected items without deleting files."),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Launch the full keyboard-driven interactive TUI (↑/↓, Space, /, sort, Trash toggle)."""
    active_console = _resolve_console(ctx, no_color=no_color)
    if dry_run:
        show_dry_run_banner(active_console)

    expanded_roots, single_base, results, eff_sort, skipped_tracked = _run_scan(
        paths=paths,
        max_depth=max_depth,
        exclude=exclude,
        ignore_file=None,
        console=active_console,
        folder_types=folder_types,
        min_size=min_size,
        older_than=older_than,
        sort_by=sort_by,
    )
    if skipped_tracked:
        show_skipped_tracked_notice(skipped_tracked, console=active_console)

    if not results:
        show_scan_results(
            [],
            console=active_console,
            base_path=single_base,
            base_paths=expanded_roots,
            sort_by=eff_sort,
        )
        return

    selected, use_trash = run_tui_selector(
        results,
        console=active_console,
        base_path=single_base,
        sort_by=eff_sort,
        use_trash=trash,
    )
    if not selected:
        active_console.print(Text("No folders selected. Nothing to clean.", style="yellow"))
        return

    if dry_run:
        active_console.print(
            build_summary_panel(
                selected,
                base_path=single_base,
                base_paths=expanded_roots,
                title="Dry-Run TUI Selection Summary",
            )
        )
        return

    if not confirm_deletion(selected, console=active_console, use_trash=use_trash):
        active_console.print(Text("Cleanup cancelled.", style="yellow"))
        return

    target_paths = [item.path for item in selected]
    size_map = {item.path: item.size_bytes for item in selected}
    with deletion_progress(len(target_paths), active_console, use_trash=use_trash) as on_progress:
        delete_result = delete_folders(
            target_paths,
            allowed_roots=expanded_roots,
            sizes=size_map,
            require_cleanable=True,
            use_trash=use_trash,
            on_progress=on_progress,
        )

    record_sweep(
        command="tui",
        items_cleaned=delete_result.deleted_count,
        freed_bytes=delete_result.freed_bytes,
        used_trash=use_trash,
    )
    show_delete_summary(delete_result, console=active_console, base_path=single_base)
    if delete_result.has_errors:
        raise typer.Exit(code=1)


@app.command(
    epilog="Examples:\n\n  devsweep stats\n\n  devsweep stats --json\n\n  devsweep stats --reset",
)
def stats(
    ctx: typer.Context,
    reset: Annotated[
        bool,
        typer.Option("--reset", help="Clear recorded local cleanup history."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Output lifetime statistics as JSON."),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Display lifetime disk space reclaimed by DevSweep."""
    active_console = _resolve_console(ctx, no_color=no_color)
    if reset:
        reset_history()
        if not json_output:
            active_console.print(Text("Cleanup history cleared.", style="yellow"))
            return

    summary = summarize_history(load_history())
    if json_output:
        typer.echo(format_stats_json(summary))
        return
    show_stats_panel(summary, console=active_console)


@config_app.command("show")
def config_show(
    ctx: typer.Context,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Display the currently active DevSweep configuration and its source path."""
    active_console = _resolve_console(ctx, no_color=no_color)
    cfg = load_config()
    source = str(cfg.source_path) if cfg.source_path is not None else "built-in defaults"
    lines = [
        f"Source:                {source}",
        f"trash:                 {cfg.trash}",
        f"older_than:            {cfg.older_than or '-'}",
        f"min_size:              {cfg.min_size or '-'}",
        f"sort:                  {cfg.sort}",
        f"max_depth:             {cfg.max_depth if cfg.max_depth is not None else '-'}",
        f"strict_markers:        {cfg.strict_markers}",
        f"include_tracked:       {cfg.include_tracked}",
        f"include_named_volumes: {cfg.include_named_volumes}",
        f"exclude:               {', '.join(cfg.exclude) if cfg.exclude else '-'}",
    ]
    active_console.print("\n".join(lines))


@config_app.command("init")
def config_init(
    ctx: typer.Context,
    global_config: Annotated[
        bool,
        typer.Option("--global", "-g", help="Write user-level config instead of ./devsweep.toml."),
    ] = False,
    force: Annotated[
        bool,
        typer.Option("--force", "-f", help="Overwrite an existing config file."),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Generate a starter `devsweep.toml` configuration file."""
    active_console = _resolve_console(ctx, no_color=no_color)
    target = get_user_config_path() if global_config else (Path.cwd() / "devsweep.toml")
    try:
        written = write_default_config(target, force=force)
    except FileExistsError as exc:
        show_error(
            str(exc),
            console=active_console,
            hint="Pass --force to overwrite the existing configuration file.",
        )
        raise typer.Exit(code=1) from exc
    except OSError as exc:
        show_error(f"Unable to write config file: {exc}", console=active_console)
        raise typer.Exit(code=1) from exc

    active_console.print(Text(f"Created DevSweep config at {written}", style="bold green"))


if __name__ == "__main__":
    app()
