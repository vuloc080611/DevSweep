"""Command-line interface for DevSweep."""

import os
import shutil
import sys
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.text import Text

from devsweep import __version__
from devsweep.audit_history import (
    AuditComparison,
    build_audit_snapshot,
    compare_audit_snapshots,
    load_audit_snapshots,
    record_audit_snapshot,
)
from devsweep.caches import (
    check_ollama_available,
    clean_global_caches,
    clean_huggingface_repos,
    list_ollama_models,
    parse_cache_categories,
    remove_ollama_models,
    scan_global_caches,
    scan_huggingface_repos,
)
from devsweep.cleaner import delete_folders
from devsweep.config import (
    DevSweepConfig,
    get_user_config_path,
    load_config,
    validate_config_file,
    write_default_config,
)
from devsweep.display import (
    build_docker_summary_panel,
    build_summary_panel,
    confirm_deletion,
    confirm_docker_deletion,
    confirm_global_clean,
    confirm_hf_clean,
    confirm_ollama_removal,
    deletion_progress,
    docker_clean_progress,
    format_audit_json,
    format_check_json,
    format_docker_results_json,
    format_doctor_json,
    format_global_caches_json,
    format_hf_repos_json,
    format_history_entry_json,
    format_history_json,
    format_ollama_models_json,
    format_recommendations_json,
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
    select_hf_interactive,
    select_ollama_interactive,
    show_audit_dashboard,
    show_check_result,
    show_delete_summary,
    show_docker_clean_summary,
    show_docker_results,
    show_doctor_report,
    show_dry_run_banner,
    show_error,
    show_global_caches,
    show_global_clean_summary,
    show_hf_repos,
    show_history_entry_detail,
    show_history_table,
    show_ollama_models,
    show_protected_named_volumes_notice,
    show_recommendations_panel,
    show_scan_results,
    show_skipped_active_venv_notice,
    show_skipped_dirty_notice,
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
from devsweep.doctor import run_doctor_checks
from devsweep.errors import ConfigValidationError, ExitCode
from devsweep.history import (
    get_history_entry,
    load_history,
    record_sweep,
    reset_history,
    summarize_history,
)
from devsweep.models import SCHEMA_VERSION, CleanupStatus, ScanResult
from devsweep.providers import create_default_registry
from devsweep.recommend import build_cleanup_recommendations
from devsweep.reports import (
    format_audit_csv,
    format_audit_html,
    format_audit_markdown,
    format_docker_results_csv,
    format_docker_results_markdown,
    format_global_caches_csv,
    format_global_caches_markdown,
    format_scan_results_csv,
    format_scan_results_markdown,
    normalize_export_format,
)
from devsweep.risk import filter_by_max_risk, parse_risk_level
from devsweep.rules import explain_directory_rule, list_active_rules
from devsweep.scanner import (
    expand_scan_roots,
    filter_by_max_size,
    filter_by_min_age,
    filter_by_min_size,
    filter_by_protect_recent,
    filter_out_folder_types,
    parse_folder_types,
    scan_paths,
)
from devsweep.schedule import generate_schedule_snippet
from devsweep.schema import VALID_SCHEMA_TARGETS, get_json_schema
from devsweep.tui import is_interactive_tty, run_tui_selector, run_universal_tui
from devsweep.utils import format_size, parse_duration, parse_size, resolve_user_path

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
        "  devsweep tui --all\n\n"
        "  devsweep scan . --older-than 30d --format md\n\n"
        "  devsweep clean ./projects --trash --interactive\n\n"
        "  devsweep global ollama list\n\n"
        "  devsweep doctor\n\n"
        "  devsweep check . --warn-above 2GB --fail"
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
        "  devsweep global ollama list\n\n"
        "  devsweep global hf scan\n\n"
        "  devsweep global clean --interactive --trash"
    ),
    no_args_is_help=True,
)
ollama_app = typer.Typer(
    name="ollama",
    help="Inspect and safely remove individual local Ollama LLM models via `ollama rm`.",
    epilog="Examples:\n\n  devsweep global ollama list\n\n  devsweep global ollama clean --interactive",
    no_args_is_help=True,
)
hf_app = typer.Typer(
    name="hf",
    help="Inspect and safely remove individual cached HuggingFace Hub models, datasets, and spaces.",
    epilog="Examples:\n\n  devsweep global hf scan\n\n  devsweep global hf clean --interactive --trash",
    no_args_is_help=True,
)
config_app = typer.Typer(
    name="config",
    help="Inspect, validate, or generate a `devsweep.toml` configuration file.",
    epilog=(
        "Examples:\n\n"
        "  devsweep config show\n\n"
        "  devsweep config validate\n\n"
        "  devsweep config init\n\n"
        "  devsweep config init --global"
    ),
    no_args_is_help=True,
)
history_app = typer.Typer(
    name="history",
    help="Inspect recorded cleanup transactions, status, and restore guidance.",
    epilog="Examples:\n\n  devsweep history\n\n  devsweep history show 20261217-001\n\n  devsweep history --json",
    invoke_without_command=True,
)
global_app.add_typer(ollama_app, name="ollama")
global_app.add_typer(hf_app, name="hf")
app.add_typer(docker_app, name="docker")
app.add_typer(global_app, name="global")
app.add_typer(config_app, name="config")
app.add_typer(history_app, name="history")


@dataclass(slots=True)
class _ScanRunOutcome:
    """Bundled results and safety notices returned by `_run_scan`."""

    expanded_roots: list[Path]
    single_base: Path | None
    results: list[ScanResult]
    sort_by: str
    skipped_tracked: list[Path]
    skipped_active_venvs: list[Path]
    skipped_dirty: list[Path]
    config: DevSweepConfig
    include_active_venv: bool
    include_tracked: bool = False


def _emit_report_payload(payload: str, output: Path | None, console: Console) -> None:
    """Write report payload to `--output` file if given, otherwise echo to stdout."""
    if output is not None:
        target = output.expanduser()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(payload + "\n", encoding="utf-8")
        except OSError as exc:
            show_error(
                f"Failed to write report to {output}: {exc}",
                console=console,
                hint="Verify the destination directory is writable.",
            )
            raise typer.Exit(code=1) from exc
        return
    typer.echo(payload)


def _resolve_format(
    fmt: str | None,
    json_output: bool,
    console: Console,
    *,
    allow_html: bool = False,
) -> str:
    try:
        return normalize_export_format(fmt, json_flag=json_output, allow_html=allow_html)
    except ValueError as exc:
        supported = "table, json, md, csv, html" if allow_html else "table, json, md, csv"
        show_error(
            str(exc),
            console=console,
            hint=f"Supported formats: {supported}.",
        )
        raise typer.Exit(code=1) from exc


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


def _resolve_quiet(ctx: typer.Context, quiet: bool = False) -> bool:
    root_quiet = bool(ctx.obj.get("quiet", False)) if ctx.obj else False
    return quiet or root_quiet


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
    max_risk: str | None = None,
    older_than: str | None = None,
    protect_recent: str | None = None,
    sort_by: str | None = None,
    top: int | None = None,
    strict_markers: bool | None = None,
    include_tracked: bool | None = None,
    include_active_venv: bool | None = None,
    skip_dirty: bool | None = None,
    quiet: bool = False,
) -> _ScanRunOutcome:
    """Validate targets, apply config defaults & filters, and return scan results."""
    cfg = load_config()
    eff_max_depth = max_depth if max_depth is not None else cfg.max_depth
    eff_exclude = list(cfg.exclude) + list(exclude or ())
    eff_exclude_types_raw = list(cfg.exclude_types) + list(exclude_types or ())
    eff_min_size = min_size if min_size is not None else cfg.min_size
    eff_max_size = max_size if max_size is not None else cfg.max_size
    eff_max_risk_raw = max_risk if max_risk is not None else cfg.max_risk
    eff_older_than = older_than if older_than is not None else cfg.older_than
    eff_protect_recent = protect_recent if protect_recent is not None else cfg.protect_recent
    eff_sort = (sort_by if sort_by is not None else cfg.sort).lower().strip()
    eff_strict_markers = strict_markers if strict_markers is not None else cfg.strict_markers
    eff_include_tracked = include_tracked if include_tracked is not None else cfg.include_tracked
    eff_include_active_venv = (
        include_active_venv if include_active_venv is not None else cfg.include_active_venv
    )
    eff_skip_dirty = skip_dirty if skip_dirty is not None else cfg.skip_dirty

    if eff_sort not in _VALID_SORTS:
        show_error(
            f"Unknown sort mode: {eff_sort!r}.",
            console=console,
            hint="Use --sort size, --sort age, or --sort path.",
        )
        raise typer.Exit(code=1)

    parsed_max_risk = None
    if eff_max_risk_raw is not None:
        try:
            parsed_max_risk = parse_risk_level(eff_max_risk_raw)
        except ValueError as exc:
            show_error(
                str(exc),
                console=console,
                hint="Use --max-risk safe, --max-risk regenerable, or --max-risk caution.",
            )
            raise typer.Exit(code=int(ExitCode.USAGE_ERROR)) from exc

    raw_paths = paths if paths else [Path(".")]
    home_norm = os.path.normcase(str(Path.home().expanduser().resolve()))

    try:
        parsed_types = parse_folder_types(folder_types)
        parsed_exclude_types = parse_folder_types(eff_exclude_types_raw or None)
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
    if eff_max_size is not None:
        try:
            max_size_bytes = parse_size(eff_max_size)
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

    protect_recent_td: timedelta | None = None
    if eff_protect_recent is not None:
        try:
            protect_recent_td = parse_duration(eff_protect_recent)
        except ValueError as exc:
            show_error(
                str(exc),
                console=console,
                hint="Use a number with a time unit, for example: --protect-recent 7d or 24h.",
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
    skipped_active_venvs: list[Path] = []
    skipped_dirty: list[Path] = []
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
            skip_active_venv=not eff_include_active_venv,
            skip_dirty=eff_skip_dirty,
            custom_rules=cfg.custom_rules,
            skipped_tracked=skipped_tracked,
            skipped_active_venvs=skipped_active_venvs,
            skipped_dirty=skipped_dirty,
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
                    skip_active_venv=not eff_include_active_venv,
                    skip_dirty=eff_skip_dirty,
                    custom_rules=cfg.custom_rules,
                    skipped_tracked=skipped_tracked,
                    skipped_active_venvs=skipped_active_venvs,
                    skipped_dirty=skipped_dirty,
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
                    skip_active_venv=not eff_include_active_venv,
                    skip_dirty=eff_skip_dirty,
                    custom_rules=cfg.custom_rules,
                    skipped_tracked=skipped_tracked,
                    skipped_active_venvs=skipped_active_venvs,
                    skipped_dirty=skipped_dirty,
                )

    results = filter_out_folder_types(results, parsed_exclude_types)
    results = filter_by_min_size(results, min_size_bytes)
    results = filter_by_max_size(results, max_size_bytes)
    results = filter_by_min_age(results, min_age)
    results = filter_by_protect_recent(results, protect_recent_td)
    if parsed_max_risk is not None:
        results = filter_by_max_risk(results, parsed_max_risk)
    results = sort_scan_results(results, sort_by=eff_sort)
    if top is not None and top > 0:
        results = results[:top]

    single_base = expanded_roots[0] if len(expanded_roots) == 1 else None
    return _ScanRunOutcome(
        expanded_roots=expanded_roots,
        single_base=single_base,
        results=results,
        sort_by=eff_sort,
        skipped_tracked=skipped_tracked,
        skipped_active_venvs=skipped_active_venvs,
        skipped_dirty=skipped_dirty,
        config=cfg,
        include_active_venv=eff_include_active_venv,
        include_tracked=eff_include_tracked,
    )


def _show_safety_notices(outcome: _ScanRunOutcome, console: Console, *, quiet: bool = False) -> None:
    if quiet:
        return
    if outcome.skipped_tracked:
        show_skipped_tracked_notice(outcome.skipped_tracked, console=console)
    if outcome.skipped_active_venvs:
        show_skipped_active_venv_notice(outcome.skipped_active_venvs, console=console)
    if outcome.skipped_dirty:
        show_skipped_dirty_notice(outcome.skipped_dirty, console=console)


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
    quiet: Annotated[
        bool,
        typer.Option("--quiet", "-q", help="Suppress progress spinners and informational notices."),
    ] = False,
) -> None:
    """DevSweep CLI entrypoint."""
    _ = show_version
    ctx.ensure_object(dict)
    ctx.obj["no_color"] = no_color
    ctx.obj["quiet"] = quiet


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
    include_active_venv: Annotated[
        bool | None,
        typer.Option(
            "--include-active-venv",
            help="Include currently active Python virtualenvs (protected by default).",
        ),
    ] = None,
    skip_dirty: Annotated[
        bool | None,
        typer.Option(
            "--skip-dirty",
            help="Skip artifacts inside Git repositories that have uncommitted changes.",
        ),
    ] = None,
    protect_recent: Annotated[
        str | None,
        typer.Option(
            "--protect-recent",
            help="Exclude recently modified projects (e.g. 7d, 24h).",
        ),
    ] = None,
    max_risk: Annotated[
        str | None,
        typer.Option(
            "--max-risk",
            help="Only include artifacts at or below this risk tier: safe, regenerable, or caution.",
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
    export_format: Annotated[
        str | None,
        typer.Option(
            "--format",
            "-f",
            help="Output format: table (default), json, md, or csv.",
        ),
    ] = None,
    output_file: Annotated[
        Path | None,
        typer.Option(
            "--output",
            "-o",
            help="Write the --json or --format report to this file instead of standard output.",
        ),
    ] = None,
    quiet: Annotated[
        bool,
        typer.Option("--quiet", "-q", help="Suppress progress spinners and notices."),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Scan one or more directories and display cleanable folders."""
    active_console = _resolve_console(ctx, no_color=no_color)
    eff_quiet = _resolve_quiet(ctx, quiet=quiet)
    fmt = _resolve_format(export_format, json_output, active_console)
    if output_file is not None and fmt == "table":
        typer.echo(
            "Error: --output needs --json or --format (json, md, csv), so the report is machine-readable.",
            err=True,
        )
        raise typer.Exit(code=2)
    if dry_run and fmt == "table" and not eff_quiet:
        show_dry_run_banner(active_console)

    outcome = _run_scan(
        paths=paths,
        max_depth=max_depth,
        exclude=exclude,
        ignore_file=ignore_file,
        console=active_console,
        folder_types=folder_types,
        exclude_types=exclude_types,
        min_size=min_size,
        max_size=max_size,
        max_risk=max_risk,
        older_than=older_than,
        protect_recent=protect_recent,
        sort_by=sort_by,
        top=top,
        strict_markers=strict_markers,
        include_tracked=include_tracked,
        include_active_venv=include_active_venv,
        skip_dirty=skip_dirty,
        quiet=eff_quiet or fmt != "table",
    )
    if fmt != "table":
        if fmt == "json":
            payload = format_scan_results_json(
                outcome.results, targets=outcome.expanded_roots, sort_by=outcome.sort_by
            )
        elif fmt == "md":
            payload = format_scan_results_markdown(outcome.results, sort_by=outcome.sort_by)
        else:
            payload = format_scan_results_csv(outcome.results, sort_by=outcome.sort_by)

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

    _show_safety_notices(outcome, active_console, quiet=eff_quiet)

    show_scan_results(
        outcome.results,
        console=active_console,
        base_path=outcome.single_base,
        base_paths=outcome.expanded_roots,
        sort_by=outcome.sort_by,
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
    include_active_venv: Annotated[
        bool | None,
        typer.Option(
            "--include-active-venv",
            help="Include currently active Python virtualenvs (protected by default).",
        ),
    ] = None,
    skip_dirty: Annotated[
        bool | None,
        typer.Option(
            "--skip-dirty",
            help="Skip artifacts inside Git repositories that have uncommitted changes.",
        ),
    ] = None,
    protect_recent: Annotated[
        str | None,
        typer.Option("--protect-recent", help="Exclude recently modified projects (e.g. 7d, 24h)."),
    ] = None,
    max_risk: Annotated[
        str | None,
        typer.Option(
            "--max-risk",
            help="Only clean artifacts at or below this risk tier: safe, regenerable, or caution.",
        ),
    ] = None,
    force_in_use: Annotated[
        bool,
        typer.Option(
            "--force-in-use",
            help="Allow cleaning directories flagged as currently in use by a lockfile or active process.",
        ),
    ] = False,
    allow_modified: Annotated[
        bool,
        typer.Option(
            "--allow-modified",
            help="Allow cleaning directories modified between scan and delete (disables mtime TOCTOU guard).",
        ),
    ] = False,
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
    quiet: Annotated[
        bool,
        typer.Option("--quiet", "-q", help="Suppress progress spinners and notices."),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Scan and safely clean developer artifacts across one or more paths."""
    active_console = _resolve_console(ctx, no_color=no_color)
    eff_quiet = _resolve_quiet(ctx, quiet=quiet)
    cfg = load_config()
    use_trash = trash if trash is not None else cfg.trash

    if dry_run and not eff_quiet:
        show_dry_run_banner(active_console)

    outcome = _run_scan(
        paths=paths,
        max_depth=max_depth,
        exclude=exclude,
        ignore_file=ignore_file,
        console=active_console,
        folder_types=folder_types,
        exclude_types=exclude_types,
        min_size=min_size,
        max_size=max_size,
        max_risk=max_risk,
        older_than=older_than,
        protect_recent=protect_recent,
        sort_by=sort_by,
        top=top,
        strict_markers=strict_markers,
        include_tracked=include_tracked,
        include_active_venv=include_active_venv,
        skip_dirty=skip_dirty,
        quiet=eff_quiet,
    )

    _show_safety_notices(outcome, active_console, quiet=eff_quiet)

    if not outcome.results:
        show_scan_results(
            [],
            console=active_console,
            base_path=outcome.single_base,
            base_paths=outcome.expanded_roots,
            sort_by=outcome.sort_by,
        )
        return

    if interactive:
        if is_interactive_tty():
            selected, use_trash = run_tui_selector(
                outcome.results,
                console=active_console,
                base_path=outcome.single_base,
                sort_by=outcome.sort_by,
                use_trash=use_trash,
            )
        else:
            selected = select_folders_interactive(
                outcome.results,
                console=active_console,
                base_path=outcome.single_base,
                sort_by=outcome.sort_by,
            )
        if not selected:
            active_console.print(Text("No folders selected. Nothing to clean.", style="yellow"))
            return
    else:
        selected = sort_scan_results(outcome.results, sort_by=outcome.sort_by)
        show_scan_results(
            selected,
            console=active_console,
            base_path=outcome.single_base,
            base_paths=outcome.expanded_roots,
            sort_by=outcome.sort_by,
        )

    if dry_run:
        if interactive:
            active_console.print(
                build_summary_panel(
                    selected,
                    base_path=outcome.single_base,
                    base_paths=outcome.expanded_roots,
                    title="Dry-Run Selection Summary",
                )
            )
        return

    if not yes and not confirm_deletion(selected, console=active_console, use_trash=use_trash):
        active_console.print(Text("Cleanup cancelled.", style="yellow"))
        return

    target_paths = [item.path for item in selected]
    size_map = {item.path: item.size_bytes for item in selected}
    mtime_map = (
        None
        if allow_modified
        else {item.path: item.modified_time.timestamp() for item in selected}
    )

    with deletion_progress(len(target_paths), active_console, use_trash=use_trash) as on_progress:
        delete_result = delete_folders(
            target_paths,
            allowed_roots=outcome.expanded_roots,
            sizes=size_map,
            require_cleanable=True,
            use_trash=use_trash,
            allow_active_venv=outcome.include_active_venv,
            allow_git_tracked=outcome.include_tracked,
            allow_in_use=force_in_use,
            expected_max_mtimes=mtime_map,
            custom_rules=outcome.config.custom_rules,
            on_progress=on_progress,
        )

    entry = record_sweep(
        command="clean",
        items_cleaned=delete_result.deleted_count,
        freed_bytes=delete_result.freed_bytes,
        used_trash=use_trash,
        status=delete_result.status,
        failed_count=delete_result.failed_count,
        skipped_count=delete_result.skipped_count,
        items=delete_result.records,
    )
    show_delete_summary(
        delete_result,
        console=active_console,
        base_path=outcome.single_base,
        cleanup_id=entry.cleanup_id if entry is not None else None,
    )
    if delete_result.status == CleanupStatus.PARTIAL_SUCCESS:
        raise typer.Exit(code=int(ExitCode.PARTIAL_SUCCESS))
    if delete_result.has_errors:
        raise typer.Exit(code=int(ExitCode.ERROR))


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
    export_format: Annotated[
        str | None,
        typer.Option("--format", "-f", help="Output format: table (default), json, md, or csv."),
    ] = None,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write `--json` or `--format` output to a file path."),
    ] = None,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """List unused Docker dangling images, stopped containers, anonymous volumes, and build cache."""
    active_console = _resolve_console(ctx, no_color=no_color)
    fmt = _resolve_format(export_format, json_output, active_console)
    if output is not None and fmt == "table":
        show_error(
            "--output requires --json or --format (json, md, csv).",
            console=active_console,
            hint="Pass --json or --format md alongside --output.",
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

    if dry_run and fmt == "table":
        show_dry_run_banner(active_console)

    _ensure_docker_available(active_console)

    use_legacy_call = not eff_include_named and parsed_types is None
    protected_named: list[str] = []
    if fmt != "table":
        if use_legacy_call:
            resources = scan_docker_resources()
        else:
            resources, protected_named = scan_docker_resources_detailed(
                include_named_volumes=eff_include_named,
                resource_types=parsed_types,
            )
        if fmt == "json":
            payload = format_docker_results_json(resources, protected_named_volumes=protected_named)
        elif fmt == "md":
            payload = format_docker_results_markdown(
                resources, protected_named_volumes=protected_named
            )
        else:
            payload = format_docker_results_csv(resources)
        _emit_report_payload(payload, output, active_console)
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
    export_format: Annotated[
        str | None,
        typer.Option("--format", "-f", help="Output format: table (default), json, md, or csv."),
    ] = None,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write `--json` or `--format` output to a file path."),
    ] = None,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Scan global package manager, browser, IDE, and AI/ML model caches."""
    active_console = _resolve_console(ctx, no_color=no_color)
    fmt = _resolve_format(export_format, json_output, active_console)
    if output is not None and fmt == "table":
        show_error(
            "--output requires --json or --format (json, md, csv).",
            console=active_console,
            hint="Pass --json or --format md alongside --output.",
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

    if fmt != "table":
        items = scan_global_caches(categories=parsed_cats)
        if fmt == "json":
            payload = format_global_caches_json(items)
        elif fmt == "md":
            payload = format_global_caches_markdown(items)
        else:
            payload = format_global_caches_csv(items)
        _emit_report_payload(payload, output, active_console)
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


# ---- Granular Ollama & HuggingFace Hub Commands ----


@ollama_app.command("list")
def ollama_list(
    ctx: typer.Context,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Output installed Ollama models as JSON."),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """List installed local Ollama LLM models with disk sizes."""
    active_console = _resolve_console(ctx, no_color=no_color)
    available, reason = check_ollama_available()
    if not available:
        show_error(
            reason or "Ollama is unavailable.",
            console=active_console,
            hint="Install Ollama or ensure the Ollama service is running.",
        )
        raise typer.Exit(code=int(ExitCode.EXTERNAL_TOOL_ERROR))

    models = list_ollama_models()
    if json_output:
        typer.echo(format_ollama_models_json(models))
        return
    show_ollama_models(models, console=active_console)


@ollama_app.command("clean")
def ollama_clean(
    ctx: typer.Context,
    models: Annotated[
        list[str] | None,
        typer.Argument(help="Specific Ollama model names to remove (e.g. llama3:8b)."),
    ] = None,
    interactive: Annotated[
        bool,
        typer.Option("--interactive", "-i", help="Interactively choose Ollama models to remove."),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", "-n", help="Preview selected Ollama models without removing."),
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
    """Safely remove selected local Ollama models via `ollama rm <model>`."""
    active_console = _resolve_console(ctx, no_color=no_color)
    available, reason = check_ollama_available()
    if not available:
        show_error(
            reason or "Ollama is unavailable.",
            console=active_console,
            hint="Install Ollama or ensure the Ollama service is running.",
        )
        raise typer.Exit(code=int(ExitCode.EXTERNAL_TOOL_ERROR))

    if dry_run:
        show_dry_run_banner(active_console)

    installed = list_ollama_models()
    if not installed:
        show_ollama_models([], console=active_console)
        return

    if models:
        requested = set(models)
        selected = [m for m in installed if m.name in requested]
        missing = sorted(requested - {m.name for m in selected})
        if missing:
            show_error(
                f"Ollama model(s) not found: {', '.join(missing)}",
                console=active_console,
                hint="Run `devsweep global ollama list` to inspect installed models.",
            )
            raise typer.Exit(code=1)
    elif interactive:
        selected = select_ollama_interactive(installed, console=active_console)
        if not selected:
            active_console.print(Text("No Ollama models selected. Nothing to clean.", style="yellow"))
            return
    else:
        selected = installed
        show_ollama_models(selected, console=active_console)

    if dry_run:
        return

    if not yes and not confirm_ollama_removal(selected, console=active_console):
        active_console.print(Text("Ollama cleanup cancelled.", style="yellow"))
        return

    removed, failed, reclaimed = remove_ollama_models(selected, dry_run=False)
    record_sweep(
        command="ollama",
        items_cleaned=len(removed),
        freed_bytes=reclaimed,
        used_trash=False,
    )
    active_console.print(
        Text.assemble(
            ("Removed ", "bold"),
            (f"{len(removed)} Ollama model(s)", "bold cyan"),
            (" | Reclaimed ", "dim"),
            (format_size(reclaimed), "bold green"),
            (" | Errors: ", "dim"),
            (str(len(failed)), "bold red" if failed else "bold green"),
        )
    )
    for name, err in failed:
        active_console.print(Text.assemble(("  [Failed] ", "bold red"), (f"{name}: {err}", "")))
    if failed:
        raise typer.Exit(code=1)


@hf_app.command("scan")
def hf_scan(
    ctx: typer.Context,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Output cached HuggingFace Hub repos as JSON."),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """List individual cached HuggingFace Hub models, datasets, and spaces."""
    active_console = _resolve_console(ctx, no_color=no_color)
    repos = scan_huggingface_repos()
    if json_output:
        typer.echo(format_hf_repos_json(repos))
        return
    show_hf_repos(repos, console=active_console)


@hf_app.command("clean")
def hf_clean(
    ctx: typer.Context,
    trash: Annotated[
        bool | None,
        typer.Option("--trash/--permanent", "-T", help="Move cached repos to OS Trash."),
    ] = None,
    interactive: Annotated[
        bool,
        typer.Option("--interactive", "-i", help="Interactively choose HuggingFace repos to clean."),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", "-n", help="Preview selected HuggingFace repos without removing."),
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
    """Safely remove individual cached HuggingFace Hub models, datasets, and spaces."""
    active_console = _resolve_console(ctx, no_color=no_color)
    cfg = load_config()
    use_trash = trash if trash is not None else cfg.trash
    if dry_run:
        show_dry_run_banner(active_console)

    repos = scan_huggingface_repos()
    if not repos:
        show_hf_repos([], console=active_console)
        return

    if interactive:
        selected = select_hf_interactive(repos, console=active_console)
        if not selected:
            active_console.print(
                Text("No HuggingFace repos selected. Nothing to clean.", style="yellow")
            )
            return
    else:
        selected = repos
        show_hf_repos(selected, console=active_console)

    if dry_run:
        return

    if not yes and not confirm_hf_clean(selected, console=active_console, use_trash=use_trash):
        active_console.print(Text("HuggingFace cleanup cancelled.", style="yellow"))
        return

    cleaned, failed, reclaimed = clean_huggingface_repos(
        selected, dry_run=False, use_trash=use_trash
    )
    record_sweep(
        command="huggingface",
        items_cleaned=len(cleaned),
        freed_bytes=reclaimed,
        used_trash=use_trash,
    )
    active_console.print(
        Text.assemble(
            ("Cleaned ", "bold"),
            (f"{len(cleaned)} HuggingFace repo(s)", "bold cyan"),
            (" | Reclaimed ", "dim"),
            (format_size(reclaimed), "bold green"),
            (" | Errors: ", "dim"),
            (str(len(failed)), "bold red" if failed else "bold green"),
        )
    )
    for name, err in failed:
        active_console.print(Text.assemble(("  [Failed] ", "bold red"), (f"{name}: {err}", "")))
    if failed:
        raise typer.Exit(code=1)


# ---- Unified Audit, Universal TUI, Doctor, Check, Schema & Stats Commands ----


@app.command(
    epilog="Examples:\n\n  devsweep audit .\n\n  devsweep audit ~ --format md --output audit.md",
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
    top: Annotated[
        int,
        typer.Option("--top", min=1, help="Number of largest space consumers to display."),
    ] = 10,
    compare: Annotated[
        bool,
        typer.Option(
            "--compare",
            "-c",
            help="Compare current audit disk usage against the previous recorded audit snapshot.",
        ),
    ] = False,
    no_save: Annotated[
        bool,
        typer.Option("--no-save", help="Do not record this audit snapshot to audit history."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit audit summary as machine-readable JSON."),
    ] = False,
    export_format: Annotated[
        str | None,
        typer.Option("--format", "-f", help="Output format: table (default), json, md, or csv."),
    ] = None,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write `--json` or `--format` report to a file path."),
    ] = None,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Run a unified X-Ray audit across project artifacts, global/AI caches, and Docker."""
    active_console = _resolve_console(ctx, no_color=no_color)
    fmt = _resolve_format(export_format, json_output, active_console, allow_html=True)
    if output is not None and fmt == "table":
        show_error(
            "--output requires --json or --format (json, md, csv, html).",
            console=active_console,
            hint="Pass --json or --format html alongside --output.",
        )
        raise typer.Exit(code=1)
    outcome = _run_scan(
        paths=paths,
        max_depth=max_depth,
        exclude=None,
        ignore_file=None,
        console=active_console,
        quiet=True,
    )

    if fmt != "table":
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
        usage = shutil.disk_usage(outcome.expanded_roots[0] if outcome.expanded_roots else Path.home())
        disk_free = usage.free
        disk_total = usage.total
    except OSError:
        pass

    snapshot = build_audit_snapshot(
        roots=outcome.expanded_roots,
        project_items=outcome.results,
        global_items=global_items,
        docker_items=docker_items,
        disk_free_bytes=disk_free,
        disk_total_bytes=disk_total,
    )
    comparison: AuditComparison | None = None
    if compare:
        previous_snaps = load_audit_snapshots()
        if previous_snaps:
            comparison = compare_audit_snapshots(previous_snaps[-1], snapshot)
        elif fmt == "table":
            active_console.print(
                Text(
                    "No previous audit snapshot found yet — saving this run as baseline for future --compare.",
                    style="dim",
                )
            )
    if not no_save:
        record_audit_snapshot(snapshot)

    recommendations = build_cleanup_recommendations(
        project_items=outcome.results,
        global_items=global_items,
        docker_items=docker_items,
    )

    if fmt != "table":
        if fmt == "json":
            payload = format_audit_json(
                project_items=outcome.results,
                global_items=global_items,
                docker_items=docker_items,
                docker_available=docker_ok,
                disk_free_bytes=disk_free,
                disk_total_bytes=disk_total,
                top_n=top,
                comparison=comparison,
                recommendations=recommendations,
            )
        elif fmt == "md":
            payload = format_audit_markdown(
                project_items=outcome.results,
                global_items=global_items,
                docker_items=docker_items,
                docker_available=docker_ok,
                disk_free_bytes=disk_free,
                disk_total_bytes=disk_total,
            )
        elif fmt == "html":
            payload = format_audit_html(
                project_items=outcome.results,
                global_items=global_items,
                docker_items=docker_items,
                docker_available=docker_ok,
                disk_free_bytes=disk_free,
                disk_total_bytes=disk_total,
                top_n=top,
            )
        else:
            payload = format_audit_csv(
                project_items=outcome.results,
                global_items=global_items,
                docker_items=docker_items,
            )
        _emit_report_payload(payload, output, active_console)
        return

    show_audit_dashboard(
        project_items=outcome.results,
        global_items=global_items,
        docker_items=docker_items,
        docker_available=docker_ok,
        disk_free_bytes=disk_free,
        disk_total_bytes=disk_total,
        top_n=top,
        comparison=comparison,
        recommendations=recommendations,
        console=active_console,
    )


@app.command(
    epilog="Examples:\n\n  devsweep recommend .\n\n  devsweep recommend ~ --stale-days 14 --json",
)
def recommend(
    ctx: typer.Context,
    paths: Annotated[
        list[Path] | None,
        typer.Argument(help="Workspace path(s) to analyze for cleanup recommendations."),
    ] = None,
    max_depth: Annotated[
        int | None,
        typer.Option("--max-depth", "-d", min=0, help="Maximum directory depth for workspace scan."),
    ] = None,
    stale_days: Annotated[
        int,
        typer.Option(
            "--stale-days",
            min=1,
            help="Age threshold in days before regenerable dependencies are recommended to clean.",
        ),
    ] = 30,
    limit: Annotated[
        int,
        typer.Option("--limit", "-n", min=1, help="Maximum number of recommendations to display."),
    ] = 8,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit cleanup recommendations as machine-readable JSON."),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Generate transparent, rule-based cleanup recommendations across projects, caches, and Docker."""
    active_console = _resolve_console(ctx, no_color=no_color)
    outcome = _run_scan(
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
            active_console, message="Analyzing workspace, global caches, and Docker for recommendations..."
        ):
            global_items = scan_global_caches()
            docker_ok, _ = check_docker_available()
            docker_items = scan_docker_resources() if docker_ok else []

    summary = build_cleanup_recommendations(
        project_items=outcome.results,
        global_items=global_items,
        docker_items=docker_items,
        stale_days=stale_days,
        limit=limit,
    )
    if json_output:
        _emit_report_payload(format_recommendations_json(summary), None, active_console)
        return
    show_recommendations_panel(summary, console=active_console)


@app.command(
    epilog="Examples:\n\n  devsweep tui .\n\n  devsweep tui --all\n\n  devsweep tui ~/projects --older-than 30d",
)
def tui(
    ctx: typer.Context,
    paths: Annotated[
        list[Path] | None,
        typer.Argument(help="One or more directory paths to open in the interactive TUI."),
    ] = None,
    all_tabs: Annotated[
        bool,
        typer.Option(
            "--all",
            "-a",
            help="Launch the 4-tab Universal TUI across Projects, Global/AI Caches, Docker, and Ollama.",
        ),
    ] = False,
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
    exclude_types: Annotated[
        list[str] | None,
        typer.Option("--exclude-type", "-X", help="Exclude specific artifact types."),
    ] = None,
    min_size: Annotated[
        str | None,
        typer.Option("--min-size", help="Only include folders at least this large (e.g. 50MB)."),
    ] = None,
    max_size: Annotated[
        str | None,
        typer.Option("--max-size", help="Only include folders no larger than this size."),
    ] = None,
    older_than: Annotated[
        str | None,
        typer.Option("--older-than", "--older", help="Only include stale projects (e.g. 30d)."),
    ] = None,
    protect_recent: Annotated[
        str | None,
        typer.Option("--protect-recent", help="Exclude recently modified projects (e.g. 7d)."),
    ] = None,
    max_risk: Annotated[
        str | None,
        typer.Option(
            "--max-risk",
            help="Only include artifacts at or below this risk tier: safe, regenerable, or caution.",
        ),
    ] = None,
    include_active_venv: Annotated[
        bool | None,
        typer.Option("--include-active-venv", help="Include currently active virtualenvs."),
    ] = None,
    skip_dirty: Annotated[
        bool | None,
        typer.Option("--skip-dirty", help="Skip artifacts inside dirty Git repositories."),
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
    """Launch the keyboard-driven interactive TUI (or 4-tab Universal TUI with `--all`)."""
    active_console = _resolve_console(ctx, no_color=no_color)
    if dry_run:
        show_dry_run_banner(active_console)

    outcome = _run_scan(
        paths=paths,
        max_depth=max_depth,
        exclude=exclude,
        ignore_file=None,
        console=active_console,
        folder_types=folder_types,
        exclude_types=exclude_types,
        min_size=min_size,
        max_size=max_size,
        max_risk=max_risk,
        older_than=older_than,
        protect_recent=protect_recent,
        sort_by=sort_by,
        include_active_venv=include_active_venv,
        skip_dirty=skip_dirty,
    )
    _show_safety_notices(outcome, active_console)

    if all_tabs:
        with scanning_spinner(
            active_console, message="Loading Global/AI caches, Docker, and Ollama models..."
        ):
            global_items = scan_global_caches()
            docker_ok, _ = check_docker_available()
            docker_items = scan_docker_resources() if docker_ok else []
            ollama_ok, _ = check_ollama_available()
            ollama_items = list_ollama_models() if ollama_ok else []

        sel_proj, sel_glob, sel_dock, sel_olla, use_trash = run_universal_tui(
            project_items=outcome.results,
            global_items=global_items,
            docker_items=docker_items,
            ollama_items=ollama_items,
            console=active_console,
            base_path=outcome.single_base,
            use_trash=trash,
        )
        total_sel = len(sel_proj) + len(sel_glob) + len(sel_dock) + len(sel_olla)
        if total_sel == 0:
            active_console.print(Text("No items selected. Nothing to clean.", style="yellow"))
            return

        if dry_run:
            total_b = (
                sum(i.size_bytes for i in sel_proj)
                + sum(i.size_bytes for i in sel_glob)
                + sum(i.size_bytes for i in sel_dock)
                + sum(i.size_bytes for i in sel_olla)
            )
            active_console.print(
                Text(
                    f"Dry-run selection: {total_sel} item(s) ({format_size(total_b)}) "
                    f"[Projects={len(sel_proj)}, Global={len(sel_glob)}, "
                    f"Docker={len(sel_dock)}, Ollama={len(sel_olla)}]",
                    style="bold yellow",
                )
            )
            return

        has_errors = False
        if sel_proj and confirm_deletion(sel_proj, console=active_console, use_trash=use_trash):
            target_paths = [item.path for item in sel_proj]
            size_map = {item.path: item.size_bytes for item in sel_proj}
            with deletion_progress(
                len(target_paths), active_console, use_trash=use_trash
            ) as on_progress:
                del_res = delete_folders(
                    target_paths,
                    allowed_roots=outcome.expanded_roots,
                    sizes=size_map,
                    require_cleanable=True,
                    use_trash=use_trash,
                    allow_active_venv=outcome.include_active_venv,
                    custom_rules=outcome.config.custom_rules,
                    on_progress=on_progress,
                )
            record_sweep(
                command="tui",
                items_cleaned=del_res.deleted_count,
                freed_bytes=del_res.freed_bytes,
                used_trash=use_trash,
            )
            show_delete_summary(del_res, console=active_console, base_path=outcome.single_base)
            has_errors = has_errors or del_res.has_errors

        if sel_glob and confirm_global_clean(sel_glob, console=active_console, use_trash=use_trash):
            with global_clean_progress(len(sel_glob), active_console) as on_g_prog:
                g_res = clean_global_caches(
                    sel_glob, dry_run=False, use_trash=use_trash, on_progress=on_g_prog
                )
            record_sweep(
                command="global",
                items_cleaned=g_res.cleaned_count,
                freed_bytes=g_res.reclaimed_bytes,
                used_trash=use_trash,
            )
            show_global_clean_summary(g_res, console=active_console)
            has_errors = has_errors or g_res.has_errors

        if sel_dock and confirm_docker_deletion(sel_dock, console=active_console):
            with docker_clean_progress(len(sel_dock), active_console) as on_d_prog:
                d_res = clean_docker_resources(sel_dock, dry_run=False, on_progress=on_d_prog)
            record_sweep(
                command="docker",
                items_cleaned=d_res.cleaned_count,
                freed_bytes=d_res.reclaimed_bytes,
                used_trash=False,
            )
            show_docker_clean_summary(d_res, console=active_console)
            has_errors = has_errors or d_res.has_errors

        if sel_olla and confirm_ollama_removal(sel_olla, console=active_console):
            removed, failed, reclaimed = remove_ollama_models(sel_olla, dry_run=False)
            record_sweep(
                command="ollama",
                items_cleaned=len(removed),
                freed_bytes=reclaimed,
                used_trash=False,
            )
            active_console.print(
                Text(
                    f"Removed {len(removed)} Ollama model(s), reclaimed {format_size(reclaimed)}.",
                    style="bold green",
                )
            )
            has_errors = has_errors or bool(failed)

        if has_errors:
            raise typer.Exit(code=1)
        return

    if not outcome.results:
        show_scan_results(
            [],
            console=active_console,
            base_path=outcome.single_base,
            base_paths=outcome.expanded_roots,
            sort_by=outcome.sort_by,
        )
        return

    selected, use_trash = run_tui_selector(
        outcome.results,
        console=active_console,
        base_path=outcome.single_base,
        sort_by=outcome.sort_by,
        use_trash=trash,
    )
    if not selected:
        active_console.print(Text("No folders selected. Nothing to clean.", style="yellow"))
        return

    if dry_run:
        active_console.print(
            build_summary_panel(
                selected,
                base_path=outcome.single_base,
                base_paths=outcome.expanded_roots,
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
            allowed_roots=outcome.expanded_roots,
            sizes=size_map,
            require_cleanable=True,
            use_trash=use_trash,
            allow_active_venv=outcome.include_active_venv,
            custom_rules=outcome.config.custom_rules,
            on_progress=on_progress,
        )

    record_sweep(
        command="tui",
        items_cleaned=delete_result.deleted_count,
        freed_bytes=delete_result.freed_bytes,
        used_trash=use_trash,
    )
    show_delete_summary(delete_result, console=active_console, base_path=outcome.single_base)
    if delete_result.has_errors:
        raise typer.Exit(code=1)


@app.command(
    epilog="Examples:\n\n  devsweep doctor\n\n  devsweep doctor --json",
)
def doctor(
    ctx: typer.Context,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Output environment diagnostics as JSON."),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Inspect OS, Trash, Git, Active Venv, Docker, Ollama, and config readiness."""
    active_console = _resolve_console(ctx, no_color=no_color)
    checks = run_doctor_checks()
    if json_output:
        typer.echo(format_doctor_json(checks))
        return
    show_doctor_report(checks, console=active_console)


@app.command(
    epilog=(
        "Examples:\n\n"
        "  devsweep check . --warn-above 2GB\n\n"
        "  devsweep check ~/projects --warn-above 5GB --fail\n\n"
        "  devsweep check . --warn-above 500MB --json"
    ),
)
def check(
    ctx: typer.Context,
    paths: Annotated[
        list[Path] | None,
        typer.Argument(help="One or more directory paths to check against the size budget."),
    ] = None,
    warn_above: Annotated[
        str,
        typer.Option(
            "--warn-above",
            "-w",
            help="Reclaimable size threshold (e.g. 500MB, 2GB, 10GB).",
        ),
    ] = "1GB",
    fail: Annotated[
        bool,
        typer.Option(
            "--fail",
            help="Exit with code 10 when reclaimable space exceeds --warn-above (for CI/cron).",
        ),
    ] = False,
    max_depth: Annotated[
        int | None,
        typer.Option("--max-depth", "-d", min=0, help="Maximum directory depth to scan."),
    ] = None,
    older_than: Annotated[
        str | None,
        typer.Option("--older-than", help="Only count projects untouched for at least this duration."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Output threshold check result as JSON."),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Check whether reclaimable developer bloat exceeds a disk budget (CI & cron friendly)."""
    active_console = _resolve_console(ctx, no_color=no_color)
    try:
        threshold_bytes = parse_size(warn_above)
    except ValueError as exc:
        show_error(
            str(exc),
            console=active_console,
            hint="Use a size with units such as: --warn-above 500MB or --warn-above 2GB.",
        )
        raise typer.Exit(code=1) from exc

    outcome = _run_scan(
        paths=paths,
        max_depth=max_depth,
        exclude=None,
        ignore_file=None,
        console=active_console,
        older_than=older_than,
        quiet=json_output,
    )
    total_bytes = sum(item.size_bytes for item in outcome.results)
    exceeded = total_bytes > threshold_bytes

    if json_output:
        typer.echo(
            format_check_json(
                total_bytes=total_bytes,
                threshold_bytes=threshold_bytes,
                count=len(outcome.results),
                exceeded=exceeded,
                targets=outcome.expanded_roots,
            )
        )
    else:
        show_check_result(
            total_bytes=total_bytes,
            threshold_bytes=threshold_bytes,
            count=len(outcome.results),
            exceeded=exceeded,
            console=active_console,
        )

    if exceeded and fail:
        raise typer.Exit(code=int(ExitCode.THRESHOLD_EXCEEDED))


@app.command(
    epilog=(
        "Examples:\n\n"
        "  devsweep schema\n\n"
        "  devsweep schema --target scan\n\n"
        "  devsweep schema --target config --output devsweep.schema.json"
    ),
)
def schema(
    ctx: typer.Context,
    target: Annotated[
        str,
        typer.Option(
            "--target",
            "-t",
            help=f"Schema target: {', '.join(VALID_SCHEMA_TARGETS)}.",
        ),
    ] = "config",
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write JSON Schema to a file instead of stdout."),
    ] = None,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Emit formal Draft 2020-12 JSON Schemas for `devsweep.toml` and JSON outputs."""
    active_console = _resolve_console(ctx, no_color=no_color)
    try:
        payload = get_json_schema(target)
    except ValueError as exc:
        show_error(
            str(exc),
            console=active_console,
            hint=f"Valid targets: {', '.join(VALID_SCHEMA_TARGETS)}.",
        )
        raise typer.Exit(code=1) from exc
    _emit_report_payload(payload, output, active_console)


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


@history_app.callback()
def history_list(
    ctx: typer.Context,
    limit: Annotated[
        int,
        typer.Option("--limit", "-n", min=1, help="Maximum number of recent runs to display."),
    ] = 20,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Output cleanup history as JSON."),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """List recent cleanup transactions with status, freed space, and restorability."""
    if ctx.invoked_subcommand is not None:
        return
    active_console = _resolve_console(ctx, no_color=no_color)
    entries = list(reversed(load_history()))[:limit]
    if json_output:
        typer.echo(format_history_json(entries))
        return
    show_history_table(entries, console=active_console)


@history_app.command("show")
def history_show(
    ctx: typer.Context,
    cleanup_id: Annotated[
        str,
        typer.Argument(help="Cleanup transaction ID (e.g. 20261217-001)."),
    ],
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Output transaction details as JSON."),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Inspect per-item details and restore instructions for a single cleanup run."""
    active_console = _resolve_console(ctx, no_color=no_color)
    entry = get_history_entry(cleanup_id)
    if entry is None:
        show_error(
            f"Cleanup transaction not found: {cleanup_id}",
            console=active_console,
            hint="Run `devsweep history` to list available cleanup IDs.",
        )
        raise typer.Exit(code=int(ExitCode.ERROR))
    if json_output:
        typer.echo(format_history_entry_json(entry))
        return
    show_history_entry_detail(entry, console=active_console)


@config_app.command("show")
def config_show(
    ctx: typer.Context,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Output active configuration as structured JSON."),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Display the currently active DevSweep configuration and its source path."""
    import json

    active_console = _resolve_console(ctx, no_color=no_color)
    cfg = load_config()
    source = str(cfg.source_path) if cfg.source_path is not None else "built-in defaults"
    if json_output:
        payload: dict[str, object] = {
            "schema_version": SCHEMA_VERSION,
            "source": source,
            "source_path": str(cfg.source_path) if cfg.source_path is not None else None,
            "trash": cfg.trash,
            "older_than": cfg.older_than,
            "protect_recent": cfg.protect_recent,
            "min_size": cfg.min_size,
            "max_size": cfg.max_size,
            "max_risk": cfg.max_risk,
            "sort": cfg.sort,
            "max_depth": cfg.max_depth,
            "strict_markers": cfg.strict_markers,
            "include_tracked": cfg.include_tracked,
            "include_active_venv": cfg.include_active_venv,
            "skip_dirty": cfg.skip_dirty,
            "include_named_volumes": cfg.include_named_volumes,
            "exclude": list(cfg.exclude),
            "exclude_types": list(cfg.exclude_types),
            "custom_rules": [
                {
                    "name": r.name,
                    "dirs": list(r.dirs),
                    "markers": list(r.markers),
                    "risk": r.risk.value,
                }
                for r in cfg.custom_rules
            ],
        }
        _emit_report_payload(json.dumps(payload, indent=2), None, active_console)
        return
    lines = [
        f"Source:                {source}",
        f"trash:                 {cfg.trash}",
        f"older_than:            {cfg.older_than or '-'}",
        f"protect_recent:        {cfg.protect_recent or '-'}",
        f"min_size:              {cfg.min_size or '-'}",
        f"max_size:              {cfg.max_size or '-'}",
        f"max_risk:              {cfg.max_risk or '-'}",
        f"sort:                  {cfg.sort}",
        f"max_depth:             {cfg.max_depth if cfg.max_depth is not None else '-'}",
        f"strict_markers:        {cfg.strict_markers}",
        f"include_tracked:       {cfg.include_tracked}",
        f"include_active_venv:   {cfg.include_active_venv}",
        f"skip_dirty:            {cfg.skip_dirty}",
        f"include_named_volumes: {cfg.include_named_volumes}",
        f"exclude:               {', '.join(cfg.exclude) if cfg.exclude else '-'}",
        f"exclude_types:         {', '.join(cfg.exclude_types) if cfg.exclude_types else '-'}",
        f"custom_rules:          {len(cfg.custom_rules)}",
    ]
    active_console.print("\n".join(lines))


@config_app.command("validate")
def config_validate(
    ctx: typer.Context,
    path: Annotated[
        Path | None,
        typer.Argument(help="Optional path to a devsweep.toml file to validate."),
    ] = None,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Strictly validate a `devsweep.toml` file (exits with code 3 on errors)."""
    active_console = _resolve_console(ctx, no_color=no_color)
    if path is not None:
        target = path.expanduser()
    else:
        candidates = [Path.cwd() / "devsweep.toml", get_user_config_path()]
        found = next((p for p in candidates if p.is_file()), None)
        if found is None:
            active_console.print(
                Text("No devsweep.toml found — built-in defaults are valid.", style="green")
            )
            return
        target = found

    try:
        cfg = validate_config_file(target)
    except ConfigValidationError as exc:
        detail = "\n".join(f"  - {e}" for e in exc.errors) if exc.errors else exc.message
        show_error(
            f"{exc.message}\n{detail}",
            console=active_console,
            hint="Run `devsweep schema --target config` to inspect valid configuration keys.",
        )
        raise typer.Exit(code=int(ExitCode.CONFIG_ERROR)) from exc

    rules_note = f" ({len(cfg.custom_rules)} custom rule(s))" if cfg.custom_rules else ""
    active_console.print(
        Text(f"Configuration is valid: {target}{rules_note}", style="bold green")
    )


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


@app.command("rules")
def rules_cmd(
    ctx: typer.Context,
    explain: Annotated[
        str | None,
        typer.Option(
            "--explain",
            "-e",
            help="Explain which rule matches a specific directory name (e.g. node_modules, dist, .env).",
        ),
    ] = None,
    custom_only: Annotated[
        bool,
        typer.Option("--custom-only", help="Show only user-defined [[custom_rules]] from devsweep.toml."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Output active rules as JSON."),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Inspect active built-in & custom detection rules and explain why a directory matches."""
    import json

    from rich.table import Table

    active_console = _resolve_console(ctx, no_color=no_color)
    cfg = load_config()

    if explain is not None:
        matched = explain_directory_rule(explain, custom_rules=cfg.custom_rules)
        if json_output:
            payload: dict[str, object] = {
                "schema_version": SCHEMA_VERSION,
                "query": explain,
                "matched": matched is not None,
                "rule": matched.to_dict() if matched is not None else None,
            }
            _emit_report_payload(json.dumps(payload, indent=2), None, active_console)
            return
        if matched is None:
            active_console.print(
                Text(
                    f"No active rule matches directory {explain!r}. "
                    "Add a [[custom_rules]] entry in devsweep.toml to track it.",
                    style="yellow",
                )
            )
            return
        markers_str = ", ".join(matched.markers) if matched.markers else "none"
        lines = [
            f"Directory:       {explain}",
            f"Rule:            {matched.name} ({matched.source})",
            f"Risk Tier:       {matched.risk_level.value.upper()}",
            f"Reason:          {matched.risk_reason}",
            f"Markers:         {markers_str} ({'required' if matched.marker_required else 'optional'})",
            f"Git Tracked Guard: {'yes' if matched.git_guarded else 'standard'}",
        ]
        active_console.print("\n".join(lines))
        return

    rules = list_active_rules(custom_rules=cfg.custom_rules, custom_only=custom_only)
    if json_output:
        payload = {
            "schema_version": SCHEMA_VERSION,
            "count": len(rules),
            "rules": [r.to_dict() for r in rules],
        }
        _emit_report_payload(json.dumps(payload, indent=2), None, active_console)
        return

    if not rules:
        active_console.print(
            Text("No custom rules configured. Add [[custom_rules]] in devsweep.toml.", style="dim")
        )
        return

    table = Table(title=f"Active DevSweep Rules ({len(rules)})", show_lines=False)
    table.add_column("Rule", style="bold cyan")
    table.add_column("Source", style="dim")
    table.add_column("Risk", style="bold")
    table.add_column("Directories")
    table.add_column("Markers")
    for rule in rules:
        markers_label = ", ".join(rule.markers[:3]) if rule.markers else "-"
        if len(rule.markers) > 3:
            markers_label += f" (+{len(rule.markers) - 3})"
        if rule.marker_required and rule.markers:
            markers_label += " [req]"
        table.add_row(
            rule.name,
            rule.source,
            rule.risk_level.value.upper(),
            ", ".join(rule.dirs),
            markers_label,
        )
    active_console.print(table)


@app.command("providers")
def providers_cmd(
    ctx: typer.Context,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Output registered providers as JSON."),
    ] = False,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """List built-in and entry-point plugin CleanupProviders and their availability."""
    import json

    from rich.table import Table

    active_console = _resolve_console(ctx, no_color=no_color)
    registry = create_default_registry(load_plugins=True)
    providers = registry.list_providers()

    if json_output:
        payload = {
            "schema_version": SCHEMA_VERSION,
            "count": len(providers),
            "providers": [
                {
                    "name": p.name,
                    "description": p.description,
                    "available": p.is_available(),
                }
                for p in providers
            ],
        }
        _emit_report_payload(json.dumps(payload, indent=2), None, active_console)
        return

    table = Table(title=f"Registered DevSweep Providers ({len(providers)})")
    table.add_column("Provider", style="bold cyan")
    table.add_column("Status")
    table.add_column("Description")
    for p in providers:
        status = Text("available", style="green") if p.is_available() else Text("unavailable", style="dim")
        table.add_row(p.name, status, p.description)
    active_console.print(table)


@app.command("schedule")
def schedule_cmd(
    ctx: typer.Context,
    path: Annotated[
        Path | None,
        typer.Argument(help="Workspace path to audit on schedule (defaults to home directory)."),
    ] = None,
    cadence: Annotated[
        str,
        typer.Option("--cadence", "-c", help="Schedule cadence: daily or weekly."),
    ] = "weekly",
    platform: Annotated[
        str,
        typer.Option(
            "--platform",
            "-p",
            help="Target scheduler: auto, windows, macos, linux, or cron.",
        ),
    ] = "auto",
    warn_above: Annotated[
        str | None,
        typer.Option(
            "--warn-above",
            help="Optional disk budget threshold (e.g. 10GB) to run `devsweep check` instead of `audit`.",
        ),
    ] = None,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored terminal output."),
    ] = False,
) -> None:
    """Generate a safe, read-only scheduled audit snippet (never auto-deletes files)."""
    active_console = _resolve_console(ctx, no_color=no_color)
    cadence_norm = cadence.strip().lower()
    platform_norm = platform.strip().lower()
    if cadence_norm not in {"daily", "weekly"}:
        show_error(
            f"Unsupported cadence: {cadence!r}. Use 'daily' or 'weekly'.",
            console=active_console,
        )
        raise typer.Exit(code=int(ExitCode.USAGE_ERROR))
    if platform_norm not in {"auto", "windows", "macos", "linux", "cron"}:
        show_error(
            f"Unsupported platform: {platform!r}. Use auto, windows, macos, linux, or cron.",
            console=active_console,
        )
        raise typer.Exit(code=int(ExitCode.USAGE_ERROR))

    target = (path.expanduser() if path is not None else Path.home()).resolve()
    resolved_platform, snippet = generate_schedule_snippet(
        target,
        platform=platform_norm,  # type: ignore[arg-type]
        cadence=cadence_norm,  # type: ignore[arg-type]
        warn_above=warn_above,
    )
    active_console.print(
        Text(
            f"Read-only DevSweep schedule ({resolved_platform}, {cadence_norm}) — never deletes files:\n",
            style="bold cyan",
        )
    )
    active_console.print(snippet)


if __name__ == "__main__":
    app()
