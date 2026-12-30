"""What AI coding tools keep on disk: chat history, backups and models, on all three systems.

Almost all of it is only reported. Chat history is the user's work even when it is large, and the
tools that own it can delete it themselves. The one file DevSweep offers to move is the backup that
Cursor stopped updating.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from devsweep.scanner import measure_dir

CURSOR_BACKUP_KIND = "cursor backup"


@dataclass(slots=True)
class AiData:
    """One place where an AI tool keeps data."""

    tool: str
    what: str
    path: Path
    size_bytes: int
    advice: str
    removable: bool = False
    keep_reason: str | None = None


def editor_data_dir(app: str, home: Path) -> Path:
    """Where VS Code and its forks keep user data."""
    if sys.platform == "win32":
        roaming = os.environ.get("APPDATA")
        return (Path(roaming) if roaming else home / "AppData" / "Roaming") / app / "User"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / app / "User"
    config = os.environ.get("XDG_CONFIG_HOME")
    return (Path(config) if config else home / ".config") / app / "User"


def is_cursor_running() -> bool | None:
    """Return None when the process list cannot be read, which callers must treat as "maybe"."""
    if sys.platform == "win32":
        command = ["tasklist", "/FI", "IMAGENAME eq Cursor.exe", "/FO", "CSV", "/NH"]
    else:
        command = ["ps", "-A", "-o", "comm="]
    try:
        listing = subprocess.run(
            command, capture_output=True, text=True, errors="replace", timeout=15, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if listing.returncode != 0:
        return None
    if sys.platform == "win32":
        return "cursor.exe" in listing.stdout.casefold()
    for line in listing.stdout.casefold().splitlines():
        name = line.strip()
        if "/cursor.app/" in name or os.path.basename(name).startswith("cursor"):
            return True
    return False


def _size(path: Path) -> int:
    try:
        if path.is_file():
            return path.stat().st_size
    except OSError:
        return 0
    size = measure_dir(path)
    return size.apparent if size is not None else 0


def _cursor_backup(storage: Path, running: Callable[[], bool | None]) -> AiData | None:
    backup, live = storage / "state.vscdb.backup", storage / "state.vscdb"
    if backup.is_symlink() or not backup.is_file():
        return None
    reason: str | None = None
    if not live.is_file():
        reason = "state.vscdb is missing, so this may be the only copy of your chats"
    elif live.stat().st_size == 0 or live.stat().st_mtime < backup.stat().st_mtime:
        reason = "it is newer than state.vscdb"
    else:
        state = running()
        if state is None:
            reason = "cannot tell whether Cursor is running"
        elif state:
            reason = "quit Cursor first"
    return AiData(
        "Cursor",
        "old backup of the chat database",
        backup,
        _size(backup),
        "Cursor no longer updates it",
        removable=reason is None,
        keep_reason=reason,
    )


def scan_ai_data(
    home: Path | None = None, *, running: Callable[[], bool | None] = is_cursor_running
) -> list[AiData]:
    """Measure the data of the AI tools installed for this user, largest first."""
    base = home or Path.home()
    cursor = editor_data_dir("Cursor", base)
    ollama = os.environ.get("OLLAMA_MODELS")
    huggingface = os.environ.get("HF_HOME")
    places: list[tuple[str, str, Path, str]] = [
        ("Cursor", "chats and agent checkpoints", cursor / "globalStorage" / "state.vscdb",
         "in Cursor: Ctrl/Cmd+Shift+P, GC Agent KV Blobs"),
        ("Cursor", "data per workspace", cursor / "workspaceStorage", "holds chat titles"),
        ("VS Code", "data per workspace", editor_data_dir("Code", base) / "workspaceStorage",
         "holds Copilot chats"),
        ("Claude Code", "sessions and settings", base / ".claude",
         "Claude Code expires old sessions itself (cleanupPeriodDays)"),
        ("Codex", "sessions and settings", base / ".codex", "delete old sessions in Codex"),
        ("Gemini / Antigravity", "sessions and settings", base / ".gemini",
         "delete old conversations in the app"),
        ("Windsurf", "sessions and indexes", base / ".codeium", "delete old chats in Windsurf"),
        ("Ollama", "models", Path(ollama) if ollama else base / ".ollama" / "models",
         "devsweep global ollama clean -i"),
        ("LM Studio", "models", base / ".lmstudio" / "models", "delete models in LM Studio"),
        ("Hugging Face", "models and datasets",
         Path(huggingface) if huggingface else base / ".cache" / "huggingface",
         "devsweep global hf clean -i"),
    ]
    found = [
        AiData(tool, what, path, size, advice)
        for tool, what, path, advice in places
        if path.exists() and (size := _size(path)) > 0
    ]
    backup = _cursor_backup(cursor / "globalStorage", running)
    if backup is not None:
        found.append(backup)
    return sorted(found, key=lambda item: item.size_bytes, reverse=True)
