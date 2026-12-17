"""Best-effort activity / in-use detection to warn or skip actively running projects.

This module uses zero external dependencies and is intentionally transparent about its scope:
it checks runtime lockfiles, active Python virtualenvs, and OS-level process CWD / exclusive
lock probes where permitted. It does not guarantee catching every open handle across all OSes.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Known lockfile markers inside or beside cleanable directories that indicate an active tool.
_LOCK_MARKER_RELPATHS: tuple[str, ...] = (
    ".cargo-lock",
    "daemon.lock",
    "fileHashes.lock",
    "journal.lock",
    ".terraform.tfstate.lock.info",
    "dev/lock",
)


def _is_windows_file_locked(file_path: Path) -> bool:
    """Return True if a file on Windows is currently exclusively locked by another process."""
    if os.name != "nt" and sys.platform != "win32":
        return False
    if not file_path.is_file():
        return False
    try:
        import msvcrt

        with open(file_path, "r+b") as fh:
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                return False
            except OSError:
                return True
    except PermissionError:
        return True
    except OSError:
        return False


def _is_posix_proc_cwd_inside(target: Path) -> bool:
    """On Linux, check readable `/proc/<pid>/cwd` links for processes working inside target."""
    if not sys.platform.startswith("linux"):
        return False
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return False
    try:
        resolved_target = target.resolve()
    except OSError:
        return False

    my_pid = str(os.getpid())
    try:
        entries = list(os.scandir(proc_root))
    except OSError:
        return False

    for entry in entries:
        if not entry.name.isdigit() or entry.name == my_pid:
            continue
        cwd_link = proc_root / entry.name / "cwd"
        try:
            proc_cwd = cwd_link.resolve(strict=True)
            if proc_cwd == resolved_target or proc_cwd.is_relative_to(resolved_target):
                return True
        except OSError:
            continue
    return False


def detect_directory_in_use(path: Path) -> tuple[bool, str | None]:
    """Return (is_in_use, reason) using best-effort lockfile, virtualenv, and process checks."""
    try:
        resolved = path.expanduser().resolve()
    except OSError:
        return False, None

    from devsweep.scanner import is_active_virtualenv

    if is_active_virtualenv(resolved):
        return True, "Active Python virtualenv (VIRTUAL_ENV / CONDA_PREFIX / sys.prefix)"

    # Check explicit lockfiles inside target or project parent (.terraform.tfstate.lock.info, etc.)
    for rel in _LOCK_MARKER_RELPATHS:
        candidate = resolved / rel
        if candidate.is_file():
            if rel.endswith(".lock.info"):
                return True, f"Active state lockfile detected ({candidate.name})"
            if _is_windows_file_locked(candidate):
                return True, f"Locked build/daemon file in use ({candidate.name})"

    # Check Terraform lockfile in parent directory when scanning `.terraform`.
    if resolved.name == ".terraform":
        tf_lock = resolved.parent / ".terraform.tfstate.lock.info"
        if tf_lock.is_file():
            return True, f"Active Terraform state lock detected ({tf_lock.name})"

    # Check Next.js dev server lock/trace file if actively locked on Windows.
    if resolved.name == ".next":
        next_trace = resolved / "trace"
        if _is_windows_file_locked(next_trace):
            return True, "Next.js dev server trace file is actively locked"

    if _is_posix_proc_cwd_inside(resolved):
        return True, "A running process currently has its working directory inside this folder"

    return False, None
