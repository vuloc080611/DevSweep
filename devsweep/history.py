"""Crash-safe, cross-process locked cleanup transaction history & inspection manager."""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
import threading
import time
from collections.abc import Iterator, Sequence
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from devsweep.models import CleanupItemRecord, CleanupStatus, SweepHistoryEntry

_THREAD_LOCK = threading.Lock()
_MAX_DETAILED_RUNS = 100


def get_history_path() -> Path:
    """Return path to DevSweep's history JSON file (respects DEVSWEEP_HOME)."""
    override = os.environ.get("DEVSWEEP_HOME")
    base = Path(override).expanduser() if override else (Path.home() / ".devsweep")
    return base / "history.json"


@contextlib.contextmanager
def _history_file_lock(history_path: Path, timeout: float = 10.0) -> Iterator[None]:
    """Acquire an in-process thread lock and cross-process OS lock next to history.json."""
    lock_path = history_path.parent / ".history.lock"
    history_path.parent.mkdir(parents=True, exist_ok=True)
    with _THREAD_LOCK:
        deadline = time.monotonic() + timeout
        with open(lock_path, "a+b") as fh:
            locked = False
            try:
                while True:
                    try:
                        if sys.platform == "win32":
                            import msvcrt

                            fh.seek(0)
                            if fh.tell() == 0 and os.path.getsize(lock_path) == 0:
                                fh.write(b"0")
                                fh.flush()
                                fh.seek(0)
                            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                        else:
                            import fcntl

                            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        locked = True
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise
                        time.sleep(0.02)
                yield
            finally:
                if locked:
                    try:
                        if sys.platform == "win32":
                            import msvcrt

                            fh.seek(0)
                            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                        else:
                            import fcntl

                            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                    except OSError:
                        pass


def _atomic_write_text(path: Path, content: str) -> None:
    """Write text atomically via sibling temp file + fsync + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".history.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp_path, path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp_path.unlink()
        raise


def _parse_item_records(raw_items: Any) -> list[CleanupItemRecord]:
    if not isinstance(raw_items, list):
        return []
    records: list[CleanupItemRecord] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        try:
            records.append(
                CleanupItemRecord(
                    path=str(item["path"]),
                    size_bytes=int(item.get("size_bytes", 0)),
                    risk_level=str(item.get("risk_level", "regenerable")),
                    action=str(item.get("action", "permanent_delete")),
                    outcome=str(item.get("outcome", "cleaned")),
                    restorable=bool(item.get("restorable", False)),
                    timestamp=str(item.get("timestamp", "")),
                    error=None if item.get("error") is None else str(item["error"]),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return records


def _next_cleanup_id(existing: Sequence[SweepHistoryEntry], now: datetime) -> str:
    """Generate a human-friendly sequential ID like '20261217-001'."""
    date_prefix = now.strftime("%Y%m%d")
    max_seq = 0
    for entry in existing:
        if entry.cleanup_id.startswith(f"{date_prefix}-"):
            suffix = entry.cleanup_id.split("-", 1)[1]
            if suffix.isdigit():
                max_seq = max(max_seq, int(suffix))
    return f"{date_prefix}-{max_seq + 1:03d}"


def _load_history_unlocked(path: Path) -> list[SweepHistoryEntry]:
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []

    entries: list[SweepHistoryEntry] = []
    for idx, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            continue
        try:
            ts = str(item["timestamp"])
            used_trash = bool(item.get("used_trash", False))
            items_cleaned = int(item["items_cleaned"])
            failed_count = int(item.get("failed_count", 0))
            skipped_count = int(item.get("skipped_count", 0))
            default_status = (
                CleanupStatus.PARTIAL_SUCCESS.value
                if items_cleaned > 0 and failed_count > 0
                else (
                    CleanupStatus.FAILED.value
                    if failed_count > 0 and items_cleaned == 0
                    else CleanupStatus.SUCCESS.value
                )
            )
            cleanup_id = str(item.get("cleanup_id") or f"legacy-{idx:03d}")
            restorable = bool(item.get("restorable", used_trash and items_cleaned > 0))
            entries.append(
                SweepHistoryEntry(
                    timestamp=ts,
                    command=str(item["command"]),
                    items_cleaned=items_cleaned,
                    freed_bytes=int(item["freed_bytes"]),
                    used_trash=used_trash,
                    cleanup_id=cleanup_id,
                    status=str(item.get("status", default_status)),
                    failed_count=failed_count,
                    skipped_count=skipped_count,
                    restorable=restorable,
                    items=_parse_item_records(item.get("items")),
                    hold_id=str(item["hold_id"]) if item.get("hold_id") else None,
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return entries


def load_history(history_path: Path | None = None) -> list[SweepHistoryEntry]:
    """Load recorded cleanup history entries safely."""
    path = history_path or get_history_path()
    return _load_history_unlocked(path)


def get_history_entry(
    cleanup_id: str,
    history_path: Path | None = None,
) -> SweepHistoryEntry | None:
    """Look up a single cleanup run by exact cleanup_id."""
    needle = cleanup_id.strip()
    for entry in reversed(load_history(history_path)):
        if entry.cleanup_id == needle:
            return entry
    return None


def record_sweep(
    *,
    command: str,
    items_cleaned: int,
    freed_bytes: int,
    used_trash: bool = False,
    status: CleanupStatus | str | None = None,
    failed_count: int = 0,
    skipped_count: int = 0,
    items: Sequence[CleanupItemRecord] = (),
    hold_id: str | None = None,
    history_path: Path | None = None,
) -> SweepHistoryEntry | None:
    """Atomically append a cleanup transaction to local history (cross-process safe)."""
    if items_cleaned <= 0 and freed_bytes <= 0 and failed_count <= 0:
        return None

    path = history_path or get_history_path()
    now = datetime.now(tz=timezone.utc)

    if status is None:
        if items_cleaned > 0 and failed_count > 0:
            status_val = CleanupStatus.PARTIAL_SUCCESS.value
        elif failed_count > 0 and items_cleaned == 0:
            status_val = CleanupStatus.FAILED.value
        else:
            status_val = CleanupStatus.SUCCESS.value
    elif isinstance(status, CleanupStatus):
        status_val = status.value
    else:
        status_val = str(status)

    item_list = list(items)
    restorable = (
        any(rec.restorable for rec in item_list)
        if item_list
        else (used_trash and items_cleaned > 0)
    )

    try:
        with _history_file_lock(path):
            entries = _load_history_unlocked(path)
            cleanup_id = _next_cleanup_id(entries, now)
            entry = SweepHistoryEntry(
                timestamp=now.isoformat(),
                command=command,
                items_cleaned=items_cleaned,
                freed_bytes=max(0, freed_bytes),
                used_trash=used_trash,
                cleanup_id=cleanup_id,
                status=status_val,
                failed_count=max(0, failed_count),
                skipped_count=max(0, skipped_count),
                restorable=restorable,
                items=item_list,
                hold_id=hold_id,
            )
            entries.append(entry)

            # Trim per-item detail payloads on older runs beyond _MAX_DETAILED_RUNS
            if len(entries) > _MAX_DETAILED_RUNS:
                for old in entries[:-_MAX_DETAILED_RUNS]:
                    old.items = []

            payload = [asdict(item) for item in entries]
            _atomic_write_text(path, json.dumps(payload, indent=2))
            return entry
    except OSError:
        return None


def reset_history(history_path: Path | None = None) -> bool:
    """Clear local cleanup history file safely."""
    path = history_path or get_history_path()
    try:
        with _history_file_lock(path):
            if path.is_file():
                path.unlink()
                return True
    except OSError:
        return False
    return False


def get_trash_restore_hint() -> str:
    """Return platform-specific guidance for restoring Trash-deleted items."""
    if os.name == "nt" or sys.platform == "win32":
        return "Open Windows Recycle Bin, right-click the folder(s), and choose 'Restore'."
    if sys.platform == "darwin":
        return "Open macOS Trash in Finder, right-click the folder(s), and choose 'Put Back'."
    return "Open your desktop Trash or inspect ~/.local/share/Trash/files/ to move folder(s) back."


def summarize_history(entries: list[SweepHistoryEntry]) -> dict[str, object]:
    """Compute lifetime savings statistics from history entries."""
    total_sweeps = len(entries)
    # `purge` finishes a cleanup that was already counted when its folders were moved aside.
    total_items = sum(e.items_cleaned for e in entries if e.command != "purge")
    total_freed = sum(e.freed_bytes for e in entries)
    biggest = max(entries, key=lambda e: e.freed_bytes) if entries else None

    by_command: dict[str, dict[str, int]] = {}
    for entry in entries:
        bucket = by_command.setdefault(entry.command, {"sweeps": 0, "items": 0, "freed_bytes": 0})
        bucket["sweeps"] += 1
        bucket["items"] += entry.items_cleaned
        bucket["freed_bytes"] += entry.freed_bytes

    return {
        "total_sweeps": total_sweeps,
        "total_items_cleaned": total_items,
        "total_freed_bytes": total_freed,
        "biggest_sweep_bytes": biggest.freed_bytes if biggest else 0,
        "biggest_sweep_timestamp": biggest.timestamp if biggest else None,
        "by_command": by_command,
    }
