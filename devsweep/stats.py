"""Lightweight local cleanup history and lifetime disk-savings tracker."""

import json
import os
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from devsweep.models import SweepHistoryEntry


def get_history_path() -> Path:
    """Return path to DevSweep's history JSON file (respects DEVSWEEP_HOME)."""
    override = os.environ.get("DEVSWEEP_HOME")
    base = Path(override).expanduser() if override else (Path.home() / ".devsweep")
    return base / "history.json"


def load_history(history_path: Path | None = None) -> list[SweepHistoryEntry]:
    """Load recorded cleanup history entries, returning an empty list if missing or invalid."""
    path = history_path or get_history_path()
    if not path.is_file():
        return []

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []

    if not isinstance(raw, list):
        return []

    entries: list[SweepHistoryEntry] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            entries.append(
                SweepHistoryEntry(
                    timestamp=str(item["timestamp"]),
                    command=str(item["command"]),
                    items_cleaned=int(item["items_cleaned"]),
                    freed_bytes=int(item["freed_bytes"]),
                    used_trash=bool(item.get("used_trash", False)),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return entries


def record_sweep(
    *,
    command: str,
    items_cleaned: int,
    freed_bytes: int,
    used_trash: bool = False,
    history_path: Path | None = None,
) -> SweepHistoryEntry | None:
    """Append a completed cleanup run to local history (silent no-op on zero items or IO error)."""
    if items_cleaned <= 0 and freed_bytes <= 0:
        return None

    path = history_path or get_history_path()
    entry = SweepHistoryEntry(
        timestamp=datetime.now(tz=timezone.utc).isoformat(),
        command=command,
        items_cleaned=items_cleaned,
        freed_bytes=max(0, freed_bytes),
        used_trash=used_trash,
    )

    try:
        entries = load_history(path)
        entries.append(entry)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = [asdict(item) for item in entries]
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except OSError:
        return None

    return entry


def reset_history(history_path: Path | None = None) -> bool:
    """Clear local cleanup history file if present."""
    path = history_path or get_history_path()
    try:
        if path.is_file():
            path.unlink()
            return True
    except OSError:
        return False
    return False


def summarize_history(entries: list[SweepHistoryEntry]) -> dict[str, object]:
    """Compute lifetime savings statistics from history entries."""
    total_sweeps = len(entries)
    total_items = sum(e.items_cleaned for e in entries)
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
