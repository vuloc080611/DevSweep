"""The holding area: cleaned items wait here until `devsweep purge`, and `devsweep undo` returns them.

Items are renamed, never copied, so holding is instant and cannot half-finish. A rename only works
within one volume, which is why each volume gets its own holding folder. The manifest is written
before every move, so an interrupted run can still be undone.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from devsweep.history import _atomic_write_text, get_history_path
from devsweep.safety import HOLD_DIR_NAME
from devsweep.utils import is_path_junction, safe_rmtree, to_extended_path
from devsweep.worktrees import forget

HOME_HOLD_NAME = "hold"

# Item states. "moving" survives a crash between writing the manifest and the rename finishing.
MOVING, HELD, RESTORED, PURGED = "moving", "held", "restored", "purged"


@dataclass(slots=True)
class HeldItem:
    """One folder or file in the holding area."""

    original: str
    stored: str
    size_bytes: int
    kind: str
    state: str = MOVING
    repository: str = ""  # set for Git worktrees

    @property
    def is_present(self) -> bool:
        """Return True while the item is still waiting in the holding area."""
        return self.state in {MOVING, HELD} and os.path.lexists(to_extended_path(self.stored))


@dataclass(slots=True)
class Hold:
    """Everything one cleanup moved aside."""

    hold_id: str
    created_at: str
    command: str
    items: list[HeldItem] = field(default_factory=list)

    @property
    def present(self) -> list[HeldItem]:
        """Items that can still be restored or purged."""
        return [item for item in self.items if item.is_present]

    @property
    def size_bytes(self) -> int:
        """Bytes still occupied by this hold."""
        return sum(item.size_bytes for item in self.present)

    @property
    def created(self) -> datetime:
        """Creation time, timezone aware."""
        return datetime.fromisoformat(self.created_at)


@dataclass(slots=True)
class RestoreResult:
    """Outcome of `undo`."""

    restored: list[HeldItem] = field(default_factory=list)
    conflicts: list[tuple[HeldItem, str]] = field(default_factory=list)


@dataclass(slots=True)
class PurgeResult:
    """Outcome of `purge`. `disk_freed_bytes` is measured on the volume, not added up from sizes."""

    purged: list[HeldItem] = field(default_factory=list)
    failed: list[tuple[HeldItem, str]] = field(default_factory=list)
    disk_freed_bytes: int = 0


def get_state_dir() -> Path:
    """Return DevSweep's own data folder (respects DEVSWEEP_HOME)."""
    return get_history_path().parent


def _manifest_dir() -> Path:
    return get_state_dir() / "holds"


def _manifest_path(hold_id: str) -> Path:
    return _manifest_dir() / f"{hold_id}.json"


def save_hold(hold: Hold) -> None:
    """Write the manifest atomically."""
    _atomic_write_text(_manifest_path(hold.hold_id), json.dumps(asdict(hold), indent=2))


def new_hold(command: str) -> Hold:
    """Create an empty hold with a sortable, unique id."""
    now = datetime.now(tz=timezone.utc)
    hold_id = f"{now.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
    return Hold(hold_id=hold_id, created_at=now.isoformat(), command=command)


def _load(path: Path) -> Hold | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        items = [
            HeldItem(
                original=str(item["original"]),
                stored=str(item["stored"]),
                size_bytes=int(item["size_bytes"]),
                kind=str(item["kind"]),
                state=str(item["state"]),
                repository=str(item.get("repository", "")),
            )
            for item in raw["items"]
        ]
        hold = Hold(str(raw["hold_id"]), str(raw["created_at"]), str(raw["command"]), items)
        _ = hold.created
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return hold if hold.hold_id == path.stem else None


def list_holds(*, include_empty: bool = False) -> list[Hold]:
    """Return holds, newest first. By default only those that still hold something."""
    directory = _manifest_dir()
    if not directory.is_dir():
        return []
    holds = [hold for path in directory.glob("*.json") if (hold := _load(path)) is not None]
    holds.sort(key=lambda hold: hold.created_at, reverse=True)
    return holds if include_empty else [hold for hold in holds if hold.present]


def find_hold(hold_id: str | None) -> Hold | None:
    """Return the hold with this id (or a unique prefix), or the newest one when no id is given."""
    holds = list_holds(include_empty=hold_id is not None)
    if hold_id is None:
        return holds[0] if holds else None
    matches = [hold for hold in holds if hold.hold_id.startswith(hold_id.strip())]
    return matches[0] if len(matches) == 1 else None


def _same_device(path: Path, device: int) -> bool:
    try:
        return os.stat(path).st_dev == device
    except OSError:
        return False


def _is_mine(folder: Path) -> bool:
    """On a shared drive the holding folder may belong to somebody else, or be a planted link."""
    if folder.is_symlink() or is_path_junction(folder):
        return False
    if sys.platform != "win32" and os.lstat(folder).st_uid != os.geteuid():
        return False
    return os.access(folder, os.W_OK | os.X_OK)


def _holding_root(source: Path) -> Path:
    """Find or create the holding folder on the same volume as `source`."""
    device = os.lstat(to_extended_path(source)).st_dev
    home_hold = get_state_dir() / HOME_HOLD_NAME
    try:
        home_hold.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    if _same_device(home_hold, device):
        return home_hold

    # As close to the top of the volume as we may write.
    candidates = [parent for parent in source.parents if _same_device(parent, device)]
    for parent in reversed(candidates):
        target = parent / HOLD_DIR_NAME
        try:
            # Private, because the folders come from places others may not be able to read.
            target.mkdir(mode=0o700, exist_ok=True)
        except OSError:
            continue
        if _same_device(target, device) and _is_mine(target):
            return target
    raise OSError(f"No writable place on the same drive as {source}. Use --trash instead.")


def hold_item(
    hold: Hold, source: Path, *, size_bytes: int, kind: str, repository: str = ""
) -> HeldItem:
    """Move `source` into the holding area as part of `hold`."""
    slot = _holding_root(source) / hold.hold_id / f"{len(hold.items) + 1:04d}"
    slot.mkdir(parents=True)
    item = HeldItem(
        original=str(source),
        stored=str(slot / source.name),
        size_bytes=size_bytes,
        kind=kind,
        repository=repository,
    )
    hold.items.append(item)
    save_hold(hold)
    try:
        os.rename(to_extended_path(source), to_extended_path(item.stored))
    except OSError:
        hold.items.remove(item)
        save_hold(hold)
        _remove_empty_parents(Path(item.stored))
        raise
    item.state = HELD
    save_hold(hold)
    return item


def _remove_empty_parents(stored: Path) -> None:
    """Drop the numbered slot and the hold folder once nothing is left inside."""
    for directory in (stored.parent, stored.parent.parent):
        try:
            directory.rmdir()
        except OSError:
            return


def restore_hold(hold: Hold) -> RestoreResult:
    """Put every remaining item back where it was. Never overwrites something that is there now."""
    result = RestoreResult()
    for item in hold.present:
        original = Path(item.original)
        if not _is_inside_holding_area(Path(item.stored), hold.hold_id):
            result.conflicts.append((item, "the stored path is not inside a holding area"))
            continue
        if os.path.lexists(to_extended_path(original)):
            result.conflicts.append((item, "something new is already there"))
            continue
        try:
            original.parent.mkdir(parents=True, exist_ok=True)
            os.rename(to_extended_path(item.stored), to_extended_path(original))
        except OSError as exc:
            result.conflicts.append((item, str(exc)))
            continue
        item.state = RESTORED
        save_hold(hold)
        _remove_empty_parents(Path(item.stored))
        result.restored.append(item)
    return result


def _is_inside_holding_area(stored: Path, hold_id: str) -> bool:
    """A manifest is a text file anyone can edit, so check the path before deleting anything."""
    slot, holder, root = stored.parent, stored.parent.parent, stored.parent.parent.parent
    if holder.name != hold_id or not slot.name.isdigit():
        return False
    try:
        if stored.resolve() != stored.parent.resolve() / stored.name:
            return False
        at_home = root.resolve() == (get_state_dir() / HOME_HOLD_NAME).resolve()
    except OSError:
        return False
    return at_home or root.name == HOLD_DIR_NAME


def purge_holds(
    holds: Sequence[Hold],
    *,
    on_progress: Callable[[HeldItem, int, int], None] | None = None,
) -> PurgeResult:
    """Delete held items for good and measure how much the drives gained."""
    result = PurgeResult()
    work = [(hold, item) for hold in holds for item in hold.present]
    free_before: dict[int, tuple[Path, int]] = {}
    for _, item in work:
        area = Path(item.stored).parent.parent.parent
        try:
            free_before.setdefault(area.stat().st_dev, (area, shutil.disk_usage(area).free))
        except OSError:
            continue

    for index, (hold, item) in enumerate(work, start=1):
        if on_progress is not None:
            on_progress(item, index, len(work))
        stored = Path(item.stored)
        if not _is_inside_holding_area(stored, hold.hold_id):
            result.failed.append((item, "the stored path is not inside a holding area"))
            continue
        try:
            if stored.is_symlink() or is_path_junction(stored):
                raise OSError("the held item was replaced by a link")
            if stored.is_dir():
                safe_rmtree(stored)
            else:
                stored.unlink()
        except OSError as exc:
            result.failed.append((item, str(exc)))
            continue
        if item.repository:
            forget(Path(item.repository), Path(item.original))
        item.state = PURGED
        save_hold(hold)
        _remove_empty_parents(stored)
        result.purged.append(item)

    for area, before in free_before.values():
        try:
            result.disk_freed_bytes += max(0, shutil.disk_usage(area).free - before)
        except OSError:
            continue
    return result


def holds_older_than(holds: Sequence[Hold], age: timedelta) -> list[Hold]:
    """Return the holds created at least `age` ago."""
    limit = datetime.now(tz=timezone.utc) - age
    return [hold for hold in holds if hold.created <= limit]
