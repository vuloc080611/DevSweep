"""A cleanup plan: a plain JSON file that says what would go, why, and how to get it back.

`plan` writes it and removes nothing. A person can read it, edit it, or review it like any other
file. `apply` treats it as a wish list, not as permission: every entry passes all checks again.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from devsweep.history import _atomic_write_text
from devsweep.models import FolderType, ScanResult

PLAN_VERSION = 1
DEFAULT_PLAN_NAME = "devsweep-plan.json"
MAX_PLAN_AGE = timedelta(days=7)


class PlanError(ValueError):
    """The plan file cannot be used. The message is meant for the user."""


@dataclass(slots=True)
class PlanItem:
    """One folder in a plan."""

    path: str
    kind: str
    size_bytes: int
    risk: str
    reason: str
    rebuild: str | None
    rebuild_note: str
    modified: float


@dataclass(slots=True)
class Plan:
    """A reviewed or reviewable list of folders."""

    created_at: str
    roots: list[str]
    items: list[PlanItem] = field(default_factory=list)
    version: int = PLAN_VERSION

    @property
    def size_bytes(self) -> int:
        """Bytes the plan would move aside."""
        return sum(item.size_bytes for item in self.items)

    @property
    def age(self) -> timedelta:
        """Time since the plan was made."""
        return datetime.now(tz=timezone.utc) - datetime.fromisoformat(self.created_at)


def build_plan(results: Sequence[ScanResult], roots: Sequence[Path]) -> Plan:
    """Turn scan results into a plan. Folders that are in use are left out."""
    items = [
        PlanItem(
            path=str(item.path.resolve()),
            kind=item.folder_type.value
            if isinstance(item.folder_type, FolderType)
            else str(item.folder_type),
            size_bytes=item.size_bytes,
            risk=item.risk_level.value,
            reason=item.risk_reason,
            rebuild=item.rebuild_command,
            rebuild_note=item.rebuild_note,
            modified=item.modified_time.timestamp(),
        )
        for item in results
        if not item.in_use
    ]
    return Plan(
        created_at=datetime.now(tz=timezone.utc).isoformat(timespec="seconds"),
        roots=[str(root.resolve()) for root in roots],
        items=items,
    )


def plan_to_json(plan: Plan) -> str:
    """Serialize a plan. Paths stay readable, whatever language they are in."""
    return json.dumps(asdict(plan), indent=2, ensure_ascii=False) + "\n"


def is_plan_file(path: Path) -> bool:
    """Return True if `path` already holds a DevSweep plan, so replacing it loses nothing."""
    try:
        load_plan(path)
    except PlanError:
        return False
    return True


def save_plan(plan: Plan, target: Path) -> None:
    """Write the plan, refusing to replace a file that is something else."""
    if target.exists() and not is_plan_file(target):
        raise PlanError(f"{target} exists and is not a DevSweep plan. Choose another name with -o.")
    try:
        _atomic_write_text(target, plan_to_json(plan))
    except OSError as exc:
        raise PlanError(f"Cannot write {target}: {exc}") from exc


def load_plan(path: Path) -> Plan:
    """Read a plan written by `plan`, possibly edited by hand."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise PlanError(f"No plan at {path}. Run `devsweep plan` first.") from exc
    except (OSError, ValueError) as exc:
        raise PlanError(f"{path} is not readable JSON: {exc}") from exc
    try:
        if raw["version"] != PLAN_VERSION:
            raise PlanError(f"Plan version {raw['version']} is not supported. Run `devsweep plan`.")
        plan = Plan(
            created_at=str(raw["created_at"]),
            roots=[str(root) for root in raw["roots"]],
            items=[
                PlanItem(
                    path=str(item["path"]),
                    kind=str(item["kind"]),
                    size_bytes=int(item["size_bytes"]),
                    risk=str(item["risk"]),
                    reason=str(item["reason"]),
                    rebuild=None if item["rebuild"] is None else str(item["rebuild"]),
                    rebuild_note=str(item["rebuild_note"]),
                    modified=float(item["modified"]),
                )
                for item in raw["items"]
            ],
        )
        _ = plan.age
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, PlanError):
            raise
        raise PlanError(f"{path} is not a DevSweep plan (missing or wrong: {exc}).") from exc
    if not all(os.path.isabs(entry) for entry in (*plan.roots, *(i.path for i in plan.items))):
        raise PlanError(f"{path} contains relative paths. Run `devsweep plan` again.")
    return plan


def check_plan_age(plan: Plan) -> None:
    """Refuse a plan that is too old, or claims to come from the future."""
    if plan.age > MAX_PLAN_AGE:
        raise PlanError(
            f"This plan is {plan.age.days} days old and your projects have moved on. "
            "Run `devsweep plan` again."
        )
    if plan.age < timedelta(minutes=-5):
        raise PlanError("This plan is dated in the future. Run `devsweep plan` again.")

