"""`devsweep ai`: what coding agents leave on disk, and a skill that teaches them to help."""

from __future__ import annotations

import json
from datetime import timedelta
from importlib import resources
from pathlib import Path
from typing import Annotated

import typer
from rich import box
from rich.console import Console
from rich.table import Table
from rich.text import Text

from devsweep.ai_data import CURSOR_BACKUP_KIND, AiData, scan_ai_data
from devsweep.cli_common import record_cleanup, resolve_console, stop_if_agent
from devsweep.cli_plan import NoColor, Yes, ask
from devsweep.display import scanning_spinner, show_delete_summary, show_error
from devsweep.errors import ExitCode
from devsweep.hold import hold_item, new_hold
from devsweep.i18n import t
from devsweep.models import SCHEMA_VERSION, CleanMode, DeleteResult
from devsweep.utils import format_size, parse_duration, short_path
from devsweep.worktrees import (
    DEFAULT_IDLE,
    WORKTREE_KIND,
    Worktree,
    default_roots,
    find_worktrees,
    recheck,
)

ai_app = typer.Typer(
    name="ai",
    help="See and clean up what AI coding agents leave on disk.",
    invoke_without_command=True,
)

Paths = Annotated[
    list[Path] | None,
    typer.Argument(help="Folders with your repositories. Default: here and known agent folders."),
]
Idle = Annotated[
    str, typer.Option("--idle", help="Keep worktrees touched more recently than this.")
]


def _idle(text: str, console: Console) -> timedelta:
    try:
        return parse_duration(text)
    except ValueError as exc:
        show_error(str(exc), console=console)
        raise typer.Exit(code=int(ExitCode.USAGE_ERROR)) from exc


def _look(paths: list[Path] | None, idle: timedelta) -> tuple[list[Worktree], list[AiData]]:
    return find_worktrees(paths or default_roots(), idle=idle), scan_ai_data()


def _show_worktrees(worktrees: list[Worktree], console: Console) -> None:
    console.print(Text(t("ai.worktrees"), style="bold cyan"))
    if not worktrees:
        console.print(Text(f"  {t('ai.none')}", style="dim"))
        return
    table = Table(box=box.SIMPLE_HEAD, header_style="bold", pad_edge=False)
    table.add_column("Worktree", overflow="fold")
    table.add_column("By", no_wrap=True)
    table.add_column("Size", justify="right", style="bold green", no_wrap=True)
    table.add_column("Verdict", overflow="fold")
    for item in worktrees:
        verdict = (
            Text(t("ai.removable"), style="bold green")
            if item.keep_reason is None
            else Text(t("ai.keep", reason=item.keep_reason), style="yellow")
        )
        table.add_row(Text(short_path(item.path)), item.agent or "-", format_size(item.size_bytes), verdict)
    console.print(table)


def _show_data(data: list[AiData], console: Console) -> None:
    if not data:
        return
    console.print(Text(t("ai.data"), style="bold cyan"))
    table = Table(box=box.SIMPLE_HEAD, header_style="bold", pad_edge=False)
    table.add_column("Tool", no_wrap=True)
    table.add_column("Data")
    table.add_column("Size", justify="right", style="bold", no_wrap=True)
    table.add_column("What to do", overflow="fold")
    for item in data:
        if item.removable:
            advice = Text(t("ai.removable"), style="bold green")
        elif item.keep_reason is not None:
            advice = Text(t("ai.keep", reason=item.keep_reason), style="yellow")
        else:
            advice = Text(f"{t('ai.report_only')}. {item.advice}", style="dim")
        table.add_row(item.tool, item.what, format_size(item.size_bytes), advice)
    console.print(table)


@ai_app.callback()
def ai(ctx: typer.Context) -> None:
    """See and clean up what AI coding agents leave on disk."""
    if ctx.invoked_subcommand is None:
        ctx.invoke(scan, ctx=ctx, paths=None, idle="1d", json_output=False, no_color=False)


@ai_app.command()
def scan(
    ctx: typer.Context,
    paths: Paths = None,
    idle: Idle = "1d",
    json_output: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    no_color: NoColor = False,
) -> None:
    """List agent worktrees and the data AI tools keep. Removes nothing."""
    console = resolve_console(ctx, no_color=no_color)
    limit = _idle(idle, console)
    if json_output:
        worktrees, data = _look(paths, limit)
        payload = {
            "schema_version": SCHEMA_VERSION,
            "worktrees": [
                {
                    "path": str(item.path),
                    "repository": str(item.main),
                    "branch": item.branch,
                    "agent": item.agent,
                    "size_bytes": item.size_bytes,
                    "removable": item.keep_reason is None,
                    "keep_reason": item.keep_reason,
                }
                for item in worktrees
            ],
            "data": [
                {
                    "tool": item.tool,
                    "what": item.what,
                    "path": str(item.path),
                    "size_bytes": item.size_bytes,
                    "removable": item.removable,
                    "keep_reason": item.keep_reason,
                    "advice": item.advice,
                }
                for item in data
            ],
        }
        typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    with scanning_spinner(console, message="Asking Git about worktrees..."):
        worktrees, data = _look(paths, limit)
    _show_worktrees(worktrees, console)
    _show_data(data, console)


@ai_app.command()
def clean(
    ctx: typer.Context,
    paths: Paths = None,
    idle: Idle = "1d",
    every: Annotated[
        bool, typer.Option("--all", help="Include worktrees you made yourself.")
    ] = False,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", "-n", help="Show what would move, move nothing.")
    ] = False,
    yes: Yes = False,
    no_color: NoColor = False,
) -> None:
    """Move finished agent worktrees, and Cursor's old backup, to the holding area."""
    console = resolve_console(ctx, no_color=no_color)
    if not dry_run:
        stop_if_agent(console)
    limit = _idle(idle, console)
    with scanning_spinner(console, message="Asking Git about worktrees..."):
        worktrees, data = _look(paths, limit)
    chosen = [
        item for item in worktrees if item.keep_reason is None and (every or item.agent is not None)
    ]
    backups = [item for item in data if item.removable]
    _show_worktrees(worktrees, console)
    _show_data([item for item in data if item.removable or item.keep_reason], console)
    if not chosen and not backups:
        console.print(Text(t("ai.nothing"), style="green"))
        return
    if dry_run:
        return
    size = sum(item.size_bytes for item in chosen) + sum(item.size_bytes for item in backups)
    count = len(chosen) + len(backups)
    if not yes and not ask(t("ai.confirm", count=count, size=format_size(size)), console):
        console.print(Text(t("cancelled"), style="yellow"))
        return

    result = _hold_everything(chosen, backups, limit)
    entry = record_cleanup("ai", result)
    show_delete_summary(result, console=console, cleanup_id=entry.cleanup_id if entry else None)
    if any(item.path in result.deleted for item in chosen):
        console.print(Text(t("ai.branch"), style="dim"))
    if result.has_errors:
        raise typer.Exit(code=int(ExitCode.PARTIAL_SUCCESS if result.deleted else ExitCode.ERROR))


def _hold_everything(
    worktrees: list[Worktree], backups: list[AiData], idle: timedelta = DEFAULT_IDLE
) -> DeleteResult:
    """Check each item once more, then move it aside."""
    result = DeleteResult(mode=CleanMode.HOLD)
    hold = new_hold("ai")
    fresh = {item.path for item in scan_ai_data() if item.removable} if backups else set()

    def move(path: Path, size: int, kind: str, problem: str | None, repository: str = "") -> None:
        if problem is not None:
            result.skipped.append((path, problem))
            return
        try:
            hold_item(hold, path, size_bytes=size, kind=kind, repository=repository)
        except OSError as exc:
            result.failed.append((path, str(exc)))
            return
        result.deleted.append(path)
        result.freed_bytes += size
        result.hold_id = hold.hold_id

    for item in worktrees:
        move(item.path, item.size_bytes, WORKTREE_KIND, recheck(item, idle=idle), str(item.main))
    for backup in backups:
        problem = None if backup.path in fresh else "it changed while you were deciding"
        move(backup.path, backup.size_bytes, CURSOR_BACKUP_KIND, problem)
    return result


@ai_app.command()
def skill(
    ctx: typer.Context,
    install: Annotated[
        Path | None,
        typer.Option(
            "--install", help="Skills folder to write to, such as .claude/skills or ~/.claude/skills."
        ),
    ] = None,
    no_color: NoColor = False,
) -> None:
    """Print a skill that teaches an agent to make plans and leave the removing to you."""
    text = resources.files("devsweep").joinpath("skill/SKILL.md").read_text(encoding="utf-8")
    if install is None:
        typer.echo(text, nl=False)
        return
    console = resolve_console(ctx, no_color=no_color)
    target = install.expanduser() / "devsweep" / "SKILL.md"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    except OSError as exc:
        show_error(f"Cannot write {target}: {exc}", console=console)
        raise typer.Exit(code=int(ExitCode.ERROR)) from exc
    console.print(Text(t("ai.skill", path=target), style="green"))
