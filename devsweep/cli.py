"""Command-line interface for DevSweep."""

import os
import sys
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.text import Text

from devsweep import __version__
from devsweep.cleaner import delete_folders
from devsweep.display import (
    build_docker_summary_panel,
    build_summary_panel,
    confirm_deletion,
    confirm_docker_deletion,
    deletion_progress,
    docker_clean_progress,
    format_docker_results_json,
    format_scan_results_json,
    get_console,
    get_icon,
    multi_path_scan_progress,
    scanning_spinner,
    select_docker_interactive,
    select_folders_interactive,
    show_delete_summary,
    show_docker_clean_summary,
    show_docker_results,
    show_dry_run_banner,
    show_error,
    show_scan_results,
    show_smart_home_notice,
    sort_scan_results,
)
from devsweep.docker import (
    check_docker_available,
    clean_docker_resources,
    scan_docker_resources,
)
from devsweep.models import ScanResult
from devsweep.scanner import (
    expand_scan_roots,
    filter_by_min_size,
    parse_folder_types,
    scan_paths,
)
from devsweep.utils import parse_size, resolve_user_path

app = typer.Typer(
    name="devsweep",
    help="Scan and safely clean developer build caches and temporary artifacts.",
    epilog=(
        "Examples:\n\n"
        "  devsweep scan .\n\n"
        "  devsweep scan ./frontend ./backend --max-depth 2\n\n"
        "  devsweep scan ~ --exclude Desktop\n\n"
        "  devsweep clean ./projects --interactive\n\n"
        "  devsweep docker scan\n\n"
        "  devsweep docker clean --dry-run"
    ),
    no_args_is_help=True,
)
docker_app = typer.Typer(
    name="docker",
    help="Scan and safely clean unused Docker images, containers, volumes, and build cache.",
    epilog=(
        "Examples:\n\n"
        "  devsweep docker scan\n\n"
        "  devsweep docker clean --dry-run\n\n"
        "  devsweep docker clean --interactive\n\n"
        "  devsweep docker clean --yes"
    ),
    no_args_is_help=True,
)
app.add_typer(docker_app, name="docker")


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
    min_size: str | None = None,
    quiet: bool = False,
) -> tuple[list[Path], Path | None, list[ScanResult]]:
    """Validate target directories, handle smart home scan, and return discovered items."""
    raw_paths = paths if paths else [Path(".")]
    home_norm = os.path.normcase(str(Path.home().expanduser().resolve()))

    try:
        parsed_types = parse_folder_types(folder_types)
    except ValueError as exc:
        show_error(
            str(exc),
            console=console,
            hint="Use repeatable --type values such as: --type node_modules --type pycache.",
        )
        raise typer.Exit(code=1) from exc

    min_size_bytes: int | None = None
    if min_size is not None:
        try:
            min_size_bytes = parse_size(min_size)
        except ValueError as exc:
            show_error(
                str(exc),
                console=console,
                hint="Use a number with an optional unit, for example: --min-size 50MB or --min-size 1GB.",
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
    if quiet:
        results = scan_paths(
            raw_paths,
            max_depth=max_depth,
            exclude_patterns=exclude or (),
            ignore_file=ignore_file,
            smart_home=True,
            folder_types=parsed_types,
        )
    else:
        if requested_home:
            show_smart_home_notice(expanded_roots, used_common_home, console=console)

        if len(expanded_roots) > 1:
            with multi_path_scan_progress(len(expanded_roots), console) as on_root_progress:
                results = scan_paths(
                    raw_paths,
                    max_depth=max_depth,
                    exclude_patterns=exclude or (),
                    ignore_file=ignore_file,
                    smart_home=True,
                    on_root_progress=on_root_progress,
                    folder_types=parsed_types,
                )
        else:
            label = expanded_roots[0].name or str(expanded_roots[0])
            with scanning_spinner(console, message=f"Scanning {label}..."):
                results = scan_paths(
                    raw_paths,
                    max_depth=max_depth,
                    exclude_patterns=exclude or (),
                    ignore_file=ignore_file,
                    smart_home=True,
                    folder_types=parsed_types,
                )

    results = filter_by_min_size(results, min_size_bytes)

    single_base = expanded_roots[0] if len(expanded_roots) == 1 else None
    return expanded_roots, single_base, results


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
        "  devsweep scan ./web ./api --max-depth 2\n\n"
        "  devsweep scan ~ --exclude '*backup*' --dry-run\n\n"
        "  devsweep scan ./workspace --type node_modules --type pycache\n\n"
        "  devsweep scan ./workspace --json\n\n"
        "  devsweep scan ./workspace --no-color"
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
        typer.Option(
            "--max-depth",
            "-d",
            min=0,
            help="Maximum directory depth to scan.",
        ),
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
            help=(
                "Only include specific artifact types (repeatable or comma-separated, "
                "e.g. --type node_modules --type pycache)."
            ),
        ),
    ] = None,
    min_size: Annotated[
        str | None,
        typer.Option(
            "--min-size",
            help="Only include folders at least this large (e.g. 50MB, 1GB).",
        ),
    ] = None,
    ignore_file: Annotated[
        Path | None,
        typer.Option(
            "--ignore-file",
            help="Path to a custom gitignore-style ignore file (overrides .devsweepignore).",
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            "-n",
            help="Preview cleanable folders without deleting anything.",
        ),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Output scan results as machine-readable JSON.",
        ),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Scan one or more directories and display cleanable folders."""
    active_console = _resolve_console(ctx, no_color=no_color)
    if dry_run and not json_output:
        show_dry_run_banner(active_console)

    expanded_roots, single_base, results = _run_scan(
        paths=paths,
        max_depth=max_depth,
        exclude=exclude,
        ignore_file=ignore_file,
        console=active_console,
        folder_types=folder_types,
        min_size=min_size,
        quiet=json_output,
    )
    if json_output:
        typer.echo(format_scan_results_json(results, targets=expanded_roots))
        return

    show_scan_results(
        results,
        console=active_console,
        base_path=single_base,
        base_paths=expanded_roots,
    )


@app.command(
    epilog=(
        "Examples:\n\n"
        "  devsweep clean . --dry-run\n\n"
        "  devsweep clean ./web ./api --max-depth 2 --interactive\n\n"
        "  devsweep clean ./workspace --type node_modules --type pycache --yes\n\n"
        "  devsweep clean ./projects --exclude vendor --yes"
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
        typer.Option(
            "--max-depth",
            "-d",
            min=0,
            help="Maximum directory depth to scan.",
        ),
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
            help=(
                "Only clean specific artifact types (repeatable or comma-separated, "
                "e.g. --type node_modules --type pycache)."
            ),
        ),
    ] = None,
    min_size: Annotated[
        str | None,
        typer.Option(
            "--min-size",
            help="Only include folders at least this large (e.g. 50MB, 1GB).",
        ),
    ] = None,
    ignore_file: Annotated[
        Path | None,
        typer.Option(
            "--ignore-file",
            help="Path to a custom gitignore-style ignore file (overrides .devsweepignore).",
        ),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            "-n",
            help="Show what would be deleted without removing any files.",
        ),
    ] = False,
    interactive: Annotated[
        bool,
        typer.Option(
            "--interactive",
            "-i",
            help="Interactively choose which discovered folders to clean.",
        ),
    ] = False,
    yes: Annotated[
        bool,
        typer.Option(
            "--yes",
            "-y",
            help="Skip confirmation prompt before deletion.",
        ),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Scan and safely clean developer artifacts across one or more paths."""
    active_console = _resolve_console(ctx, no_color=no_color)
    if dry_run:
        show_dry_run_banner(active_console)

    expanded_roots, single_base, results = _run_scan(
        paths=paths,
        max_depth=max_depth,
        exclude=exclude,
        ignore_file=ignore_file,
        console=active_console,
        folder_types=folder_types,
        min_size=min_size,
    )

    if not results:
        show_scan_results(
            [],
            console=active_console,
            base_path=single_base,
            base_paths=expanded_roots,
        )
        return

    if interactive:
        selected = select_folders_interactive(
            results, console=active_console, base_path=single_base
        )
        if not selected:
            active_console.print(Text("No folders selected. Nothing to clean.", style="yellow"))
            return
    else:
        selected = sort_scan_results(results)
        show_scan_results(
            selected,
            console=active_console,
            base_path=single_base,
            base_paths=expanded_roots,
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

    if not yes and not confirm_deletion(selected, console=active_console):
        active_console.print(Text("Cleanup cancelled.", style="yellow"))
        return

    target_paths = [item.path for item in selected]
    size_map = {item.path: item.size_bytes for item in selected}

    with deletion_progress(len(target_paths), active_console) as on_progress:
        delete_result = delete_folders(
            target_paths,
            allowed_roots=expanded_roots,
            sizes=size_map,
            require_cleanable=True,
            on_progress=on_progress,
        )

    show_delete_summary(delete_result, console=active_console, base_path=single_base)
    if delete_result.has_errors:
        raise typer.Exit(code=1)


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
        "  devsweep docker scan --json\n\n"
        "  devsweep docker scan --dry-run\n\n"
        "  devsweep docker scan --no-color"
    ),
)
def docker_scan(
    ctx: typer.Context,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            "-n",
            help="Preview unused Docker resources without removing anything.",
        ),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Output unused Docker resources as machine-readable JSON.",
        ),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """List unused Docker dangling images, stopped containers, volumes, and build cache."""
    active_console = _resolve_console(ctx, no_color=no_color)
    if dry_run and not json_output:
        show_dry_run_banner(active_console)

    _ensure_docker_available(active_console)
    if json_output:
        resources = scan_docker_resources()
        typer.echo(format_docker_results_json(resources))
        return

    with scanning_spinner(active_console, message="Scanning Docker resources..."):
        resources = scan_docker_resources()

    show_docker_results(resources, console=active_console)


@docker_app.command(
    "clean",
    epilog=(
        "Examples:\n\n"
        "  devsweep docker clean --dry-run\n\n"
        "  devsweep docker clean --interactive\n\n"
        "  devsweep docker clean --yes"
    ),
)
def docker_clean(
    ctx: typer.Context,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            "-n",
            help="Show Docker resources that would be removed without deleting them.",
        ),
    ] = False,
    interactive: Annotated[
        bool,
        typer.Option(
            "--interactive",
            "-i",
            help="Interactively select which unused Docker resources to remove.",
        ),
    ] = False,
    yes: Annotated[
        bool,
        typer.Option(
            "--yes",
            "-y",
            help="Skip confirmation prompt before removing unused Docker resources.",
        ),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Safely remove unused Docker resources (never touches running containers or in-use images)."""
    active_console = _resolve_console(ctx, no_color=no_color)
    if dry_run:
        show_dry_run_banner(active_console)

    _ensure_docker_available(active_console)
    with scanning_spinner(active_console, message="Scanning Docker resources..."):
        resources = scan_docker_resources()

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

    show_docker_clean_summary(clean_result, console=active_console)
    if clean_result.has_errors:
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
