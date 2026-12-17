"""Backward-compatible façade re-exporting atomic cleanup history & lifetime stats."""

from devsweep.history import (
    get_history_entry,
    get_history_path,
    get_trash_restore_hint,
    load_history,
    record_sweep,
    reset_history,
    summarize_history,
)

__all__ = [
    "get_history_entry",
    "get_history_path",
    "get_trash_restore_hint",
    "load_history",
    "record_sweep",
    "reset_history",
    "summarize_history",
]
