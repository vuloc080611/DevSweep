"""Shared formatting, duration/size parsing, and hardened filesystem helpers."""

import os
import re
import shutil
import stat
import sys
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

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

_DURATION_INPUT_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([a-zA-Z]+)\s*$")

_DURATION_SECONDS: dict[str, float] = {
    "h": 3600.0,
    "hr": 3600.0,
    "hrs": 3600.0,
    "hour": 3600.0,
    "hours": 3600.0,
    "d": 86400.0,
    "day": 86400.0,
    "days": 86400.0,
    "w": 7 * 86400.0,
    "wk": 7 * 86400.0,
    "wks": 7 * 86400.0,
    "week": 7 * 86400.0,
    "weeks": 7 * 86400.0,
    "m": 30 * 86400.0,
    "mo": 30 * 86400.0,
    "mos": 30 * 86400.0,
    "month": 30 * 86400.0,
    "months": 30 * 86400.0,
    "y": 365 * 86400.0,
    "yr": 365 * 86400.0,
    "yrs": 365 * 86400.0,
    "year": 365 * 86400.0,
    "years": 365 * 86400.0,
}

_IO_REPARSE_TAG_MOUNT_POINT = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400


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


def format_age(dt: datetime, now: datetime | None = None) -> str:
    """Format a timestamp into a compact human-readable age (e.g. '3d ago', '4mo ago')."""
    ref = now or datetime.now(tz=timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)

    delta_seconds = max(0.0, (ref - dt).total_seconds())
    days = int(delta_seconds // 86400)
    if days == 0:
        hours = int(delta_seconds // 3600)
        return "today" if hours < 1 else f"{hours}h ago"
    if days < 14:
        return f"{days}d ago"
    if days < 60:
        return f"{days // 7}w ago"
    if days < 365:
        return f"{days // 30}mo ago"
    return f"{days // 365}y ago"


def parse_duration(raw: str) -> timedelta:
    """Parse a human-readable duration such as '30d', '2w', '3m', '1y', or '12h'."""
    match = _DURATION_INPUT_RE.match(raw)
    if match is None:
        raise ValueError(
            f"Invalid duration: {raw!r}. Use a number and unit, e.g. 30d, 2w, 3m, or 1y."
        )

    value = float(match.group(1))
    unit = match.group(2).lower()
    multiplier = _DURATION_SECONDS.get(unit)
    if multiplier is None:
        raise ValueError(
            f"Unknown duration unit: {match.group(2)!r}. Supported units: h, d, w, m/mo, y."
        )
    if value < 0:
        raise ValueError(f"Duration must be non-negative, got {raw!r}.")
    return timedelta(seconds=value * multiplier)


def to_extended_path(path: Path | str, *, force: bool = False) -> str:
    """Return a Win32 extended-length path (`\\\\?\\...`) on Windows for long-path safety."""
    raw = os.fspath(path)
    if os.name != "nt" and sys.platform != "win32":
        return raw

    if raw.startswith("\\\\?\\"):
        return raw

    # Only add extended-length prefix when forced or approaching Win32 MAX_PATH (260).
    if not force and len(raw) < 240:
        return raw

    abs_str = os.path.abspath(raw)
    if abs_str.startswith("\\\\?\\"):
        return abs_str
    if abs_str.startswith("\\\\"):
        return "\\\\?\\UNC\\" + abs_str[2:]
    return "\\\\?\\" + abs_str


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
    """Return True if path is a Windows NTFS junction (works on Python 3.10–3.14)."""
    isjunction = getattr(os.path, "isjunction", None)
    if callable(isjunction):
        try:
            return bool(isjunction(path))
        except OSError:
            return False

    # Python 3.10 / 3.11 Windows fallback: check NTFS mount-point reparse tag via lstat.
    if os.name == "nt" or sys.platform == "win32":
        try:
            st = os.lstat(path)
            reparse_tag = getattr(st, "st_reparse_tag", 0)
            if reparse_tag == _IO_REPARSE_TAG_MOUNT_POINT:
                return True
            file_attrs = getattr(st, "st_file_attributes", 0)
            if (file_attrs & _FILE_ATTRIBUTE_REPARSE_POINT) and not path.is_symlink():
                return True
        except OSError:
            return False

    return False


def _handle_readonly_retry(func: Callable[[Any], Any], path: str, exc: BaseException) -> None:
    """Clear read-only attributes on Windows/POSIX PermissionError and retry once (never follows links)."""
    if not isinstance(exc, PermissionError):
        raise exc
    if os.path.islink(path) or is_path_junction(Path(path)):
        raise exc
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
    except OSError:
        raise exc from None
    func(path)


def safe_rmtree(path: Path) -> None:
    """Remove a directory tree safely, handling Windows long paths and read-only files."""
    target: Path | str = (
        to_extended_path(path, force=len(str(path)) >= 240)
        if (os.name == "nt" or sys.platform == "win32")
        else path
    )

    if sys.version_info >= (3, 12):
        shutil.rmtree(target, onexc=_handle_readonly_retry)
    else:
        def _legacy_onerror(
            func: Callable[[Any], Any], failed_path: str, exc_info: tuple[Any, BaseException, Any]
        ) -> None:
            _handle_readonly_retry(func, failed_path, exc_info[1])

        shutil.rmtree(target, onerror=_legacy_onerror)


def parse_size(raw: str) -> int:
    """Parse a human-readable size such as '50MB', '1.5GB', '50M' or '512MiB' into bytes."""
    match = _SIZE_INPUT_RE.match(raw)
    if match is None:
        raise ValueError(
            f"Invalid size: {raw!r}. Use a number with an optional unit, e.g. 50MB or 1GB."
        )

    unit = match.group(2).lower() or "b"
    multiplier = _SIZE_INPUT_MULTIPLIERS.get(unit)
    if multiplier is None:
        supported = ", ".join(u.upper() for u in _SIZE_INPUT_MULTIPLIERS)
        raise ValueError(f"Unknown size unit: {match.group(2)!r}. Supported units: {supported}.")

    return int(float(match.group(1)) * multiplier)


def short_path(path: Path) -> str:
    """Shorten a path the way a shell prompt does. Files always keep the full one."""
    for base, prefix in ((Path.cwd(), Path()), (Path.home(), Path("~"))):
        if path != base and path.is_relative_to(base):
            return str(prefix / path.relative_to(base))
    return str(path)
