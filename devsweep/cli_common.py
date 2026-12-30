"""Options, scanning and notices shared by every DevSweep command."""

from __future__ import annotations

import io
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import typer
from rich.console import Console
from rich.text import Text

from devsweep.agent_guard import agent_refusal
from devsweep.config import DevSweepConfig, load_config
from devsweep.display import (
    get_console,
    multi_path_scan_progress,
    scanning_spinner,
    show_error,
    show_left_out_notice,
    show_skipped_active_venv_notice,
    show_skipped_dirty_notice,
    show_skipped_locked_notice,
    show_skipped_tracked_notice,
    show_smart_home_notice,
    sort_scan_results,
)
from devsweep.errors import ExitCode
from devsweep.history import record_sweep
from devsweep.models import (
    CleanMode,
    DeleteResult,
    RiskLevel,
    ScanResult,
    SweepHistoryEntry,
)
from devsweep.risk import classify_folder_risk, filter_by_max_risk, parse_risk_level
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
from devsweep.utils import parse_duration, parse_size, resolve_user_path

_VALID_SORTS = frozenset({"size", "age", "path"})


@dataclass(slots=True)
class ScanOutcome:
    """Bundled results and safety notices returned by `run_scan`."""


    expanded_roots: list[Path]
    single_base: Path | None
    results: list[ScanResult]
    sort_by: str
    skipped_tracked: list[Path]
    skipped_active_venvs: list[Path]
    skipped_dirty: list[Path]
    skipped_locked: list[tuple[Path, str]]
    left_out: list[ScanResult]
    config: DevSweepConfig
    include_active_venv: bool
    include_tracked: bool = False
    strict_markers: bool = True


def emit_report(payload: str, output: Path | None, console: Console) -> None:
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


def use_safe_encoding() -> None:
    """Never crash on a folder name the terminal's code page cannot show.

    Windows still pipes text in an old code page. Files and other programs get UTF-8 instead, and a
    terminal shows a question mark for a letter it does not know.
    """
    for stream in (sys.stdout, sys.stderr):
        if not isinstance(stream, io.TextIOWrapper):
            continue
        if stream.encoding.casefold().replace("-", "") == "utf8":
            continue
        if stream.isatty():
            stream.reconfigure(errors="replace")
        else:
            stream.reconfigure(encoding="utf-8")


def resolve_console(ctx: typer.Context, no_color: bool = False) -> Console:
    root_no_color = bool(ctx.obj.get("no_color", False)) if ctx.obj else False
    return get_console(no_color=no_color or root_no_color)


def resolve_quiet(ctx: typer.Context, quiet: bool = False) -> bool:
    root_quiet = bool(ctx.obj.get("quiet", False)) if ctx.obj else False
    return quiet or root_quiet


def choose_mode(trash: bool | None, *, prefer_trash: bool) -> CleanMode:
    """Map `--trash/--permanent` to a mode. Only the flag itself can ask for permanent deletion."""
    if trash is None:
        return CleanMode.TRASH if prefer_trash else CleanMode.HOLD
    return CleanMode.TRASH if trash else CleanMode.PERMANENT


def stop_if_agent(console: Console) -> None:
    """Exit before removing anything when an AI agent opened this shell."""
    refusal = agent_refusal()
    if refusal is not None:
        console.print(Text(refusal, style="bold yellow"))
        raise typer.Exit(code=int(ExitCode.USAGE_ERROR))


def record_cleanup(command: str, result: DeleteResult) -> SweepHistoryEntry | None:
    """Write a cleanup to history. Only space that really came back counts as freed."""
    freed = result.freed_bytes
    if result.mode is CleanMode.HOLD:
        freed = 0
    elif result.disk_freed_bytes is not None:
        freed = result.disk_freed_bytes
    return record_sweep(
        command=command,
        items_cleaned=result.deleted_count,
        freed_bytes=freed,
        used_trash=result.used_trash,
        status=result.status,
        failed_count=result.failed_count,
        skipped_count=result.skipped_count,
        items=result.records,
        hold_id=result.hold_id,
    )


def _needs_a_look(item: ScanResult, cfg: DevSweepConfig) -> bool:
    """Return True when `item` would be in the caution tier, whether or not it is busy right now."""
    assessment = classify_folder_risk(
        item.folder_type,
        marker_verified=item.marker_verified,
        custom_rules=cfg.custom_rules,
        folder_name=item.path.name,
    )
    return assessment.level is RiskLevel.CAUTION


def run_scan(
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
    leave_out_caution: bool = False,
    quiet: bool = False,
) -> ScanOutcome:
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
    skipped_locked: list[tuple[Path, str]] = []

    def scan(on_root_progress: Callable[[Path, int, int], None] | None = None) -> list[ScanResult]:
        return scan_paths(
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
            skipped_locked=skipped_locked,
        )

    if quiet:
        results = scan()
    else:
        if requested_home:
            show_smart_home_notice(expanded_roots, used_common_home, console=console)
        if len(expanded_roots) > 1:
            with multi_path_scan_progress(len(expanded_roots), console) as on_root_progress:
                results = scan(on_root_progress)
        else:
            label = expanded_roots[0].name or str(expanded_roots[0])
            with scanning_spinner(console, message=f"Scanning {label}..."):
                results = scan()

    results = filter_out_folder_types(results, parsed_exclude_types)
    results = filter_by_min_size(results, min_size_bytes)
    results = filter_by_max_size(results, max_size_bytes)
    results = filter_by_min_age(results, min_age)
    results = filter_by_protect_recent(results, protect_recent_td)
    if parsed_max_risk is not None:
        results = filter_by_max_risk(results, parsed_max_risk)
    left_out: list[ScanResult] = []
    # Naming a type or a risk level is a choice the user already made.
    if leave_out_caution and parsed_max_risk is None and parsed_types is None:
        left_out = [item for item in results if _needs_a_look(item, cfg)]
        results = [item for item in results if item not in left_out]
    results = sort_scan_results(results, sort_by=eff_sort)
    if top is not None and top > 0:
        results = results[:top]

    single_base = expanded_roots[0] if len(expanded_roots) == 1 else None
    return ScanOutcome(
        expanded_roots=expanded_roots,
        single_base=single_base,
        results=results,
        sort_by=eff_sort,
        skipped_tracked=skipped_tracked,
        skipped_active_venvs=skipped_active_venvs,
        skipped_dirty=skipped_dirty,
        skipped_locked=skipped_locked,
        left_out=left_out,
        config=cfg,
        include_active_venv=eff_include_active_venv,
        include_tracked=eff_include_tracked,
        strict_markers=eff_strict_markers,
    )


def show_safety_notices(outcome: ScanOutcome, console: Console, *, quiet: bool = False) -> None:
    if quiet:
        return
    if outcome.skipped_tracked:
        show_skipped_tracked_notice(outcome.skipped_tracked, console=console)
    if outcome.skipped_active_venvs:
        show_skipped_active_venv_notice(outcome.skipped_active_venvs, console=console)
    if outcome.skipped_dirty:
        show_skipped_dirty_notice(outcome.skipped_dirty, console=console)
    if outcome.skipped_locked:
        show_skipped_locked_notice(outcome.skipped_locked, console=console)
    if outcome.left_out:
        show_left_out_notice(outcome.left_out, console=console)
