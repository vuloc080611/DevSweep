"""Safe folder deletion, Recycle Bin/Trash support, and protected path validation logic."""

import os
import posixpath
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

from send2trash import send2trash

from devsweep.models import CustomRule, DeleteResult
from devsweep.scanner import calculate_dir_size, is_active_virtualenv, is_cleanable_folder
from devsweep.utils import is_path_junction, safe_rmtree, to_extended_path

_POSIX_ANCESTOR_PROTECTED: tuple[str, ...] = (
    "/",
    "/home",
    "/Users",
    "/tmp",
    "/var",
    "/opt",
    "/mnt",
    "/media",
    "/Applications",
    "/Volumes",
    "/private",
)

_POSIX_SYSTEM_TREE_PROTECTED: tuple[str, ...] = (
    "/bin",
    "/boot",
    "/dev",
    "/etc",
    "/lib",
    "/lib64",
    "/proc",
    "/root",
    "/run",
    "/sbin",
    "/srv",
    "/sys",
    "/usr",
    "/System",
    "/Library",
)

_WINDOWS_SYSTEM_TREE_LITERAL: tuple[str, ...] = (
    "C:\\Windows",
    "C:\\Program Files",
    "C:\\Program Files (x86)",
)

_WINDOWS_ANCESTOR_LITERAL: tuple[str, ...] = (
    "C:\\",
    "C:\\Users",
    "C:\\ProgramData",
)


def _normalize_path(path: Path) -> Path:
    """Resolve and normalize path casing for the host platform."""
    resolved = path.expanduser().resolve()
    return Path(os.path.normcase(str(resolved)))


def _is_same_or_ancestor(candidate: PurePath, protected: PurePath) -> bool:
    """Return True if candidate is identical to or a parent directory of protected."""
    if candidate == protected:
        return True
    return protected.is_relative_to(candidate)


def _is_within_tree(candidate: PurePath, protected_root: PurePath) -> bool:
    """Return True if candidate is identical to, an ancestor of, or inside protected_root."""
    return _is_same_or_ancestor(candidate, protected_root) or candidate.is_relative_to(
        protected_root
    )


def get_protected_paths() -> tuple[list[Path], list[Path]]:
    """Return (ancestor_protected, system_tree_protected) normalized paths."""
    home = Path.home()
    ancestor_raw: list[Path] = [home, home.parent]
    system_raw: list[Path] = []

    if os.name == "nt" or sys.platform == "win32":
        system_drive = os.environ.get("SystemDrive", "C:")
        system_root = (
            os.environ.get("SystemRoot")
            or os.environ.get("WINDIR")
            or f"{system_drive}\\Windows"
        )
        prog_files = os.environ.get("ProgramFiles", f"{system_drive}\\Program Files")
        prog_files_x86 = os.environ.get("ProgramFiles(x86)", f"{system_drive}\\Program Files (x86)")
        prog_data = os.environ.get("ProgramData", f"{system_drive}\\ProgramData")

        ancestor_raw.extend(
            [Path(f"{system_drive}\\"), Path(f"{system_drive}\\Users"), Path(prog_data)]
        )
        system_raw.extend([Path(system_root), Path(prog_files), Path(prog_files_x86)])
    else:
        ancestor_raw.extend(Path(p) for p in _POSIX_ANCESTOR_PROTECTED)
        system_raw.extend(Path(p) for p in _POSIX_SYSTEM_TREE_PROTECTED)

    ancestor_protected = [_normalize_path(p) for p in ancestor_raw]
    system_protected = [_normalize_path(p) for p in system_raw]
    return ancestor_protected, system_protected


def _matches_literal_cross_platform_protected(path: Path) -> bool:
    """Catch POSIX protected literals on Windows and Windows protected literals on POSIX."""
    if not path.drive and path.as_posix().startswith("/"):
        posix_path = PurePosixPath(posixpath.normpath(path.as_posix()))
        for raw_ancestor in _POSIX_ANCESTOR_PROTECTED:
            if _is_same_or_ancestor(posix_path, PurePosixPath(raw_ancestor)):
                return True
        for raw_tree in _POSIX_SYSTEM_TREE_PROTECTED:
            if _is_within_tree(posix_path, PurePosixPath(raw_tree)):
                return True

    raw_str = str(path)
    if len(raw_str) >= 2 and raw_str[1] == ":":
        win_path = PureWindowsPath(raw_str.lower())
        for raw_ancestor in _WINDOWS_ANCESTOR_LITERAL:
            if _is_same_or_ancestor(win_path, PureWindowsPath(raw_ancestor.lower())):
                return True
        for raw_tree in _WINDOWS_SYSTEM_TREE_LITERAL:
            if _is_within_tree(win_path, PureWindowsPath(raw_tree.lower())):
                return True

    return False


def is_protected_path(path: Path) -> bool:
    """Return True if path targets or threatens a critical OS or user root directory."""
    if _matches_literal_cross_platform_protected(path):
        return True

    try:
        normalized = _normalize_path(path)
    except OSError:
        return True

    # Protect every filesystem / drive root (e.g. '/', 'C:\\', 'D:\\').
    if normalized == normalized.parent or len(normalized.parts) <= 1:
        return True

    ancestor_protected, system_protected = get_protected_paths()
    for protected in ancestor_protected:
        if _is_same_or_ancestor(normalized, protected):
            return True

    for protected_tree in system_protected:
        if _is_within_tree(normalized, protected_tree):
            return True

    return False


def validate_deletion_target(
    path: Path,
    allowed_roots: Sequence[Path] | None = None,
    require_cleanable: bool = True,
    *,
    allow_active_venv: bool = False,
    custom_rules: Sequence[CustomRule] = (),
) -> tuple[bool, str | None]:
    """Validate that path is safe to delete and within allowed cleanup boundaries."""
    try:
        if path.is_symlink() or is_path_junction(path):
            return False, "Refusing to delete symlink or NTFS junction."
    except OSError as exc:
        return False, str(exc)

    try:
        resolved = path.expanduser().resolve()
    except OSError as exc:
        return False, str(exc)

    if is_protected_path(resolved):
        return False, f"Protected path cannot be deleted: {resolved}"

    if not allow_active_venv and is_active_virtualenv(resolved):
        return False, f"Refusing to delete active Python virtualenv: {resolved}"

    norm_target = _normalize_path(resolved)
    if allowed_roots is not None:
        normalized_roots = [_normalize_path(root) for root in allowed_roots]
        in_scope = any(
            norm_target != root and norm_target.is_relative_to(root)
            for root in normalized_roots
        )
        if not in_scope:
            return False, f"Path is outside allowed cleanup scope: {resolved}"

    if not resolved.exists():
        return False, f"Path does not exist: {resolved}"
    if not resolved.is_dir():
        return False, f"Path is not a directory: {resolved}"

    if require_cleanable and not is_cleanable_folder(resolved, custom_rules=custom_rules):
        return False, f"Path is not a recognized cleanable folder: {resolved}"

    return True, None


def move_to_trash(path: Path) -> None:
    """Move a validated directory to the OS Recycle Bin / Trash safely."""
    target = (
        to_extended_path(path, force=len(str(path)) >= 240)
        if (os.name == "nt" or sys.platform == "win32")
        else str(path)
    )
    send2trash(target)


def delete_folders(
    paths: Sequence[Path],
    allowed_roots: Sequence[Path] | None = None,
    sizes: Mapping[Path, int] | None = None,
    require_cleanable: bool = True,
    dry_run: bool = False,
    use_trash: bool = False,
    allow_active_venv: bool = False,
    custom_rules: Sequence[CustomRule] = (),
    on_progress: Callable[[Path, int, int], None] | None = None,
) -> DeleteResult:
    """Safely delete or move validated directories to Trash and return DeleteResult."""
    result = DeleteResult(used_trash=use_trash)
    total = len(paths)
    normalized_sizes: dict[Path, int] = (
        {_normalize_path(k): v for k, v in sizes.items()} if sizes is not None else {}
    )

    for index, raw_path in enumerate(paths, start=1):
        if on_progress is not None:
            on_progress(raw_path, index, total)

        is_valid, reason = validate_deletion_target(
            raw_path,
            allowed_roots=allowed_roots,
            require_cleanable=require_cleanable,
            allow_active_venv=allow_active_venv,
            custom_rules=custom_rules,
        )
        if not is_valid:
            result.skipped.append((raw_path, reason or "Validation failed"))
            continue

        resolved = raw_path.expanduser().resolve()
        norm_key = _normalize_path(resolved)
        folder_size = normalized_sizes.get(norm_key)
        if folder_size is None:
            folder_size = calculate_dir_size(resolved)

        if dry_run:
            action = "Dry run - no files moved to Trash" if use_trash else "Dry run - no files deleted"
            result.skipped.append((raw_path, action))
            continue

        try:
            if use_trash:
                move_to_trash(resolved)
            else:
                safe_rmtree(resolved)
        except (PermissionError, OSError, RuntimeError) as exc:
            result.failed.append((raw_path, str(exc)))
            continue

        result.deleted.append(raw_path)
        result.freed_bytes += folder_size

    return result
