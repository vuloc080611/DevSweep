"""`devsweep plan`, `apply`, `undo` and `purge`: look first, act second, change your mind later."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Annotated

import typer
from rich import box
from rich.console import Console
from rich.prompt import Confirm
from rich.table import Table
from rich.text import Text

from devsweep.cleaner import delete_folders
from devsweep.cli_common import (
    record_cleanup,
    resolve_console,
    resolve_quiet,
    run_scan,
    show_safety_notices,
    stop_if_agent,
)
from devsweep.config import load_config
from devsweep.display import (
    RISK_STYLES,
    deletion_progress,
    select_folders_interactive,
    show_delete_summary,
    show_error,
)
from devsweep.errors import ExitCode
from devsweep.history import get_history_entry, record_sweep
from devsweep.hold import (
    Hold,
    find_hold,
    holds_older_than,
    list_holds,
    purge_holds,
    restore_hold,
)
from devsweep.i18n import t
from devsweep.models import CleanMode, CleanupStatus, RiskLevel
from devsweep.plan import (
    DEFAULT_PLAN_NAME,
    PlanError,
    PlanItem,
    build_plan,
    check_plan_age,
    load_plan,
    plan_to_json,
    save_plan,
)
from devsweep.risk import classify_folder_risk
from devsweep.scanner import classify_folder
from devsweep.utils import format_size, parse_duration, short_path

START_PANEL = "Start here"

NoColor = Annotated[bool, typer.Option("--no-color", help="Disable colored terminal output.")]
Yes = Annotated[bool, typer.Option("--yes", "-y", help="Do not ask for confirmation.")]


def ask(question: str, console: Console) -> bool:
    """Ask a yes/no question. No answer means no."""
    try:
        return Confirm.ask(Text(question, style="bold yellow"), console=console, default=False)
    except (EOFError, KeyboardInterrupt):
        return False


def _fail(message: str, console: Console) -> typer.Exit:
    show_error(message, console=console)
    return typer.Exit(code=int(ExitCode.USAGE_ERROR))


def _risk_style(risk: str) -> str:
    try:
        return RISK_STYLES[RiskLevel(risk)]
    except (KeyError, ValueError):
        return ""


def _show_plan_items(items: list[PlanItem], console: Console) -> None:
    table = Table(box=box.SIMPLE_HEAD, header_style="bold", pad_edge=False)
    table.add_column("#", justify="right", style="dim")
    table.add_column("Folder", overflow="fold")
    table.add_column("Size", justify="right", style="bold green", no_wrap=True)
    table.add_column("Risk", no_wrap=True)
    table.add_column("To get it back", overflow="fold")
    for number, item in enumerate(items, start=1):
        table.add_row(
            str(number),
            Text(short_path(Path(item.path))),
            format_size(item.size_bytes),
            Text(item.risk, style=_risk_style(item.risk)),
            Text(item.rebuild or item.rebuild_note),
        )
    console.print(table)
    total = format_size(sum(item.size_bytes for item in items))
    console.print(Text.assemble((f"{len(items)} folder(s), ", "bold"), (total, "bold green")))


def plan(
    ctx: typer.Context,
    paths: Annotated[
        list[Path] | None, typer.Argument(help="Folders to look through. Default: here.")
    ] = None,
    output: Annotated[
        Path, typer.Option("--output", "-o", help="Where to save the plan.")
    ] = Path(DEFAULT_PLAN_NAME),
    interactive: Annotated[
        bool, typer.Option("--interactive", "-i", help="Pick the entries yourself.")
    ] = False,
    folder_types: Annotated[
        list[str] | None, typer.Option("--type", "-t", help="Only these artifact types.")
    ] = None,
    exclude: Annotated[
        list[str] | None, typer.Option("--exclude", "-e", help="Name or pattern to leave out.")
    ] = None,
    min_size: Annotated[
        str | None, typer.Option("--min-size", help="Only folders at least this large (50MB).")
    ] = None,
    older_than: Annotated[
        str | None, typer.Option("--older-than", help="Only projects idle for this long (30d).")
    ] = None,
    max_risk: Annotated[
        str | None,
        typer.Option("--max-risk", help="safe, regenerable (default), or caution."),
    ] = None,
    json_output: Annotated[
        bool, typer.Option("--json", help="Print the plan instead of saving it.")
    ] = False,
    quiet: Annotated[bool, typer.Option("--quiet", "-q", help="No progress or notices.")] = False,
    no_color: NoColor = False,
) -> None:
    """List what could go, why, and how to get it back. Removes nothing."""
    console = resolve_console(ctx, no_color=no_color)
    silent = json_output or resolve_quiet(ctx, quiet=quiet)
    outcome = run_scan(
        paths,
        None,
        exclude,
        None,
        console,
        folder_types=folder_types,
        min_size=min_size,
        older_than=older_than,
        max_risk=max_risk,
        leave_out_caution=not interactive,
        quiet=silent,
    )
    results = [item for item in outcome.results if not item.in_use]
    if interactive and results:
        results = select_folders_interactive(
            results, console=console, base_path=outcome.single_base, sort_by=outcome.sort_by
        )
    draft = build_plan(results, outcome.expanded_roots)

    if json_output:
        typer.echo(plan_to_json(draft), nl=False)
        return
    if not draft.items:
        show_safety_notices(outcome, console, quiet=silent)
        console.print(Text(t("plan.empty"), style="green"))
        return
    try:
        save_plan(draft, output)
    except PlanError as exc:
        raise _fail(str(exc), console) from exc
    _show_plan_items(draft.items, console)
    show_safety_notices(outcome, console, quiet=silent)
    console.print(Text(t("plan.saved", path=output), style="green"))
    console.print(Text(t("plan.next", path=output), style="cyan"))


def _with_current_risk(entry: PlanItem) -> PlanItem:
    """Show the risk DevSweep sees now, not what an edited file claims."""
    custom_rules = load_config().custom_rules
    path = Path(entry.path)
    folder_type = classify_folder(path, custom_rules=custom_rules)
    if folder_type is None:
        entry.risk = RiskLevel.PROTECTED.value
    else:
        entry.risk = classify_folder_risk(
            folder_type, custom_rules=custom_rules, folder_name=path.name
        ).level.value
    return entry


def apply(
    ctx: typer.Context,
    plan_file: Annotated[Path, typer.Argument(help="A plan made by `devsweep plan`.")] = Path(
        DEFAULT_PLAN_NAME
    ),
    skip: Annotated[
        list[int] | None, typer.Option("--skip", help="Entry number to keep (repeatable).")
    ] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", "-n", help="Check every entry, move nothing.")
    ] = False,
    yes: Yes = False,
    no_color: NoColor = False,
) -> None:
    """Clean exactly what a plan lists. Every entry is checked again first."""
    console = resolve_console(ctx, no_color=no_color)
    if not dry_run:
        stop_if_agent(console)
    try:
        wanted = load_plan(plan_file)
        check_plan_age(wanted)
    except PlanError as exc:
        raise _fail(str(exc), console) from exc
    skipped = set(skip or ())
    unknown = [number for number in skipped if not 1 <= number <= len(wanted.items)]
    if unknown:
        raise _fail(f"The plan has no entry {unknown[0]}.", console)
    items = [
        _with_current_risk(item)
        for number, item in enumerate(wanted.items, start=1)
        if number not in skipped
    ]
    if not items:
        console.print(Text(t("plan.empty"), style="green"))
        return

    _show_plan_items(items, console)
    size = format_size(sum(item.size_bytes for item in items))
    if not dry_run and not yes and not ask(t("apply.confirm", count=len(items), size=size), console):
        console.print(Text(t("cancelled"), style="yellow"))
        return

    targets = [Path(item.path) for item in items]
    with deletion_progress(len(targets), console, mode=CleanMode.HOLD) as on_progress:
        result = delete_folders(
            targets,
            allowed_roots=[Path(root) for root in wanted.roots],
            mode=CleanMode.HOLD,
            dry_run=dry_run,
            command="apply",
            expected_max_mtimes={Path(item.path): item.modified for item in items},
            custom_rules=load_config().custom_rules,
            on_progress=on_progress,
        )
    entry = None if dry_run else record_cleanup("apply", result)
    show_delete_summary(result, console=console, cleanup_id=entry.cleanup_id if entry else None)
    if result.status is CleanupStatus.PARTIAL_SUCCESS:
        raise typer.Exit(code=int(ExitCode.PARTIAL_SUCCESS))
    if result.has_errors:
        raise typer.Exit(code=int(ExitCode.ERROR))


def _show_holds(holds: list[Hold], console: Console) -> None:
    table = Table(box=box.SIMPLE_HEAD, header_style="bold", pad_edge=False)
    table.add_column("ID", style="bold cyan", no_wrap=True)
    table.add_column("When", no_wrap=True)
    table.add_column("Command")
    table.add_column("Items", justify="right")
    table.add_column("Size", justify="right", style="bold green", no_wrap=True)
    for hold in holds:
        when = datetime.fromisoformat(hold.created_at).astimezone().strftime("%Y-%m-%d %H:%M")
        table.add_row(
            hold.hold_id, when, hold.command, str(len(hold.present)), format_size(hold.size_bytes)
        )
    console.print(table)


def _find_any_hold(any_id: str | None) -> Hold | None:
    """Accept the id of a hold as well as the cleanup id that `history` shows."""
    hold = find_hold(any_id)
    if hold is None and any_id is not None:
        entry = get_history_entry(any_id)
        if entry is not None and entry.hold_id is not None:
            hold = find_hold(entry.hold_id)
    return hold


def undo(
    ctx: typer.Context,
    hold_id: Annotated[
        str | None, typer.Argument(help="Which cleanup to undo. Default: the latest.")
    ] = None,
    show_list: Annotated[
        bool, typer.Option("--list", "-l", help="Show what can still be put back.")
    ] = False,
    no_color: NoColor = False,
) -> None:
    """Put the folders of a cleanup back where they were."""
    console = resolve_console(ctx, no_color=no_color)
    if show_list:
        holds = list_holds()
        if holds:
            _show_holds(holds, console)
        else:
            console.print(Text(t("undo.none"), style="yellow"))
        return
    hold = _find_any_hold(hold_id)
    if hold is None or not hold.present:
        if hold_id is None:
            console.print(Text(t("undo.none"), style="yellow"))
            return
        raise _fail(t("undo.unknown", id=hold_id), console)

    result = restore_hold(hold)
    size = format_size(sum(item.size_bytes for item in result.restored))
    console.print(Text(t("undo.done", count=len(result.restored), size=size), style="bold green"))
    for item, reason in result.conflicts:
        console.print(Text.assemble((f"  {item.original}: ", "yellow"), reason))
        console.print(Text(f"    {item.stored}", style="dim"))
    if result.conflicts:
        raise typer.Exit(code=int(ExitCode.PARTIAL_SUCCESS))


def purge(
    ctx: typer.Context,
    hold_id: Annotated[
        str | None, typer.Argument(help="Only this cleanup. Default: everything held.")
    ] = None,
    older_than: Annotated[
        str | None, typer.Option("--older-than", help="Only what was moved this long ago (7d).")
    ] = None,
    yes: Yes = False,
    no_color: NoColor = False,
) -> None:
    """Delete held folders for good. This is what makes the drive emptier."""
    console = resolve_console(ctx, no_color=no_color)
    stop_if_agent(console)
    holds = list_holds()
    if hold_id is not None:
        chosen = _find_any_hold(hold_id)
        if chosen is None or not chosen.present:
            raise _fail(t("undo.unknown", id=hold_id), console)
        holds = [chosen]
    if older_than is not None:
        try:
            holds = holds_older_than(holds, parse_duration(older_than))
        except ValueError as exc:
            raise _fail(str(exc), console) from exc
    if not holds:
        console.print(Text(t("undo.none"), style="yellow"))
        return

    _show_holds(holds, console)
    count = sum(len(hold.present) for hold in holds)
    size = format_size(sum(hold.size_bytes for hold in holds))
    if not yes and not ask(t("purge.confirm", count=count, size=size), console):
        console.print(Text(t("cancelled"), style="yellow"))
        return

    with deletion_progress(count, console, mode=CleanMode.PERMANENT) as on_progress:
        result = purge_holds(
            holds,
            on_progress=lambda item, index, total: on_progress(Path(item.original), index, total),
        )
    record_sweep(
        command="purge",
        items_cleaned=len(result.purged),
        freed_bytes=result.disk_freed_bytes,
        failed_count=len(result.failed),
    )
    console.print(Text(t("purge.done", count=len(result.purged)), style="bold"))
    console.print(
        Text(t("freed.real", size=format_size(result.disk_freed_bytes)), style="bold green")
    )
    for item, reason in result.failed:
        console.print(Text.assemble((f"  {item.stored}: ", "bold red"), reason))
    if result.failed:
        raise typer.Exit(code=int(ExitCode.PARTIAL_SUCCESS))


def register(app: typer.Typer) -> None:
    """Attach the four commands to the main app."""
    for command in (plan, apply, undo, purge):
        app.command(rich_help_panel=START_PANEL)(command)
