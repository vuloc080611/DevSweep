"""Shared formatting and filesystem helper utilities."""

import os
import re
from pathlib import Path

_SIZE_UNITS: tuple[str, ...] = ("B", "KB", "MB", "GB", "TB", "PB")

_SIZE_INPUT_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([a-zA-Z]*)\s*$")

_SIZE_INPUT_MULTIPLIERS: dict[str, int] = {
    "b": 1,
    "kb": 1024,
    "mb": 1024**2,
    "gb": 1024**3,
    "tb": 1024**4,
    # Shorthand units (same 1024-based scale as the long forms)
    "k": 1024,
    "m": 1024**2,
    "g": 1024**3,
    "t": 1024**4,
    # IEC binary units
    "kib": 1024,
    "mib": 1024**2,
    "gib": 1024**3,
    "tib": 1024**4,
}


def format_size(size_bytes: int) -> str:
    """Format a byte count into a human-readable string (e.g. '1.5 GB', '340 MB')."""
    if size_bytes < 0:
        raise ValueError(f"size_bytes must be non-negative, got {size_bytes}")

    if size_bytes < 1024:
        return f"{size_bytes} B"

    value = float(size_bytes)
    unit_index = 0
    while value >= 1024.0 and unit_index < len(_SIZE_UNITS) - 1:
        value /= 1024.0
        unit_index += 1

    formatted = f"{value:.1f}".rstrip("0").rstrip(".")
    return f"{formatted} {_SIZE_UNITS[unit_index]}"


def is_entry_link(entry: os.DirEntry[str]) -> bool:
    """Return True if a directory entry is a symlink or Windows NTFS junction."""
    try:
        if entry.is_symlink():
            return True
        is_junction = getattr(entry, "is_junction", None)
        if callable(is_junction):
            return bool(is_junction())
        return is_path_junction(Path(entry.path))
    except OSError:
        return True


def resolve_user_path(path: Path) -> Path:
    """Expand leading `~` using Path.home() and resolve to an absolute path."""
    raw = str(path)
    if raw == "~":
        return Path.home().resolve()
    if raw.startswith(("~/", "~\\")):
        return (Path.home() / raw[2:]).resolve()
    return path.expanduser().resolve()


def is_path_junction(path: Path) -> bool:
    """Return True if path is a Windows NTFS junction (safe fallback on <3.12)."""
    isjunction = getattr(os.path, "isjunction", None)
    if callable(isjunction):
        try:
            return bool(isjunction(path))
        except OSError:
            return False
    return False


def parse_size(raw: str) -> int:
    """Parse a human-readable size such as '50MB', '1.5GB', '50M' or '512MiB' into bytes."""
    match = _SIZE_INPUT_RE.match(raw)
    if match is None:
        raise ValueError(f"Invalid size: {raw!r}. Use a number with an optional unit, e.g. 50MB or 1GB.")

    unit = match.group(2).lower() or "b"
    multiplier = _SIZE_INPUT_MULTIPLIERS.get(unit)
    if multiplier is None:
        supported = ", ".join(u.upper() for u in _SIZE_INPUT_MULTIPLIERS)
        raise ValueError(f"Unknown size unit: {match.group(2)!r}. Supported units: {supported}.")

    return int(float(match.group(1)) * multiplier)