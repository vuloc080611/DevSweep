"""`devsweep reclaim` and the screen shown by `devsweep` without a command."""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.text import Text

from devsweep import __version__
from devsweep.cli_common import resolve_console
from devsweep.cli_plan import START_PANEL, NoColor
from devsweep.display import get_icon, scanning_spinner
from devsweep.hold import list_holds
from devsweep.i18n import t
from devsweep.models import SCHEMA_VERSION
from devsweep.reclaim import Holder, find_holders
from devsweep.utils import format_size


def _show_holder(holder: Holder, console: Console) -> None:
    size = t("reclaim.unknown") if holder.size_bytes is None else format_size(holder.size_bytes)
    console.print()
    console.print(Text.assemble((holder.name, "bold cyan"), "  ", (size, "bold green")))
    console.print(Text(holder.path, style="dim"))
    console.print(Text(holder.why))
    if holder.before:
        console.print(Text(f"{t('reclaim.before')}:", style="bold yellow"))
        for line in holder.before:
            console.print(Text(f"  - {line}"))
    console.print(Text(f"{t('reclaim.steps')}:", style="bold"))
    for step in holder.steps:
        # Commands are for copying, so never wrap them.
        console.print(Text(f"  {step}", style="green"), soft_wrap=True)


def reclaim(
    ctx: typer.Context,
    json_output: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    no_color: NoColor = False,
) -> None:
    """Measure what Docker, WSL, Xcode or snap hold on to, and print how to free it."""
    console = resolve_console(ctx, no_color=no_color)
    if json_output:
        payload = {
            "schema_version": SCHEMA_VERSION,
            "holders": [asdict(holder) for holder in find_holders()],
        }
        typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    with scanning_spinner(console, message="Measuring..."):
        holders = find_holders()
    if not holders:
        console.print(Text(t("reclaim.none"), style="green"))
        return
    for holder in holders:
        _show_holder(holder, console)
    console.print()
    console.print(Text(t("reclaim.readonly"), style="dim"))


def show_home(console: Console) -> None:
    """Answer "what is this and what do I type next" without scanning anything."""
    title = Text.assemble((f"{get_icon('sweep', console)} DevSweep ", "bold cyan"), f"v{__version__}")
    console.print(title)
    # On Windows the projects often live on another drive than the user folder.
    drives = dict.fromkeys((Path.home().anchor or "/", Path.cwd().anchor or "/"))
    for drive in drives:
        try:
            usage = shutil.disk_usage(drive)
        except OSError:
            continue
        line = t("home.disk", free=format_size(usage.free), total=format_size(usage.total))
        almost_full = usage.total > 0 and usage.free / usage.total < 0.1
        prefix = f"{drive}  " if len(drives) > 1 else ""
        console.print(Text(prefix + line, style="bold red" if almost_full else "bold"))
    held = sum(hold.size_bytes for hold in list_holds())
    if held:
        console.print(Text(t("home.held", size=format_size(held)), style="yellow"))
    console.print()
    console.print(Text(t("home.start"), style="bold"))
    for command, key in (
        ("devsweep plan ~/projects", "home.plan"),
        ("devsweep apply", "home.apply"),
        ("devsweep undo", "home.undo"),
        ("devsweep purge", "home.purge"),
        ("devsweep ai", "home.ai"),
        ("devsweep reclaim", "home.reclaim"),
    ):
        console.print(Text.assemble((f"  {command:<26}", "green"), t(key)))
    console.print()
    console.print(Text(t("home.more"), style="dim"))


def register(app: typer.Typer) -> None:
    """Attach the command to the main app."""
    app.command(rich_help_panel=START_PANEL)(reclaim)
