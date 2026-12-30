"""Safe folder deletion, TOCTOU pre-delete revalidation, Recycle Bin/Trash, and transactions."""

from __future__ import annotations

import os
import posixpath
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

from send2trash import send2trash

from devsweep.activity import detect_directory_in_use
from devsweep.hold import Hold, hold_item, new_hold
from devsweep.models import (
    CleanMode,
    CleanupItemRecord,
    CustomRule,
    DeleteResult,
    FolderType,
    RiskLevel,
)
from devsweep.risk import classify_folder_risk
from devsweep.safety import find_lock_reason
from devsweep.scanner import (
    _GIT_GUARD_SENSITIVE_NAMES,
    ARTIFACT_NAMES,
    _find_git_root,
    calculate_dir_size,
    classify_folder,
    has_git_tracked_files,
    is_active_virtualenv,
    is_cleanable_folder,
)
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


def _find_symlink_or_junction_in_ancestors(
    raw_path: Path,
    allowed_roots: Sequence[Path] | None = None,
) -> Path | None:
    """Walk un-resolved path segments below allowed_roots to detect TOCTOU parent symlink swaps."""
    abs_unnormalized = Path(os.path.abspath(os.fspath(raw_path.expanduser())))
    stop_norms: set[str] = set()
    if allowed_roots is not None:
        for root in allowed_roots:
            try:
                stop_norms.add(os.path.normcase(os.path.abspath(os.fspath(root.expanduser()))))
                stop_norms.add(os.path.normcase(str(root.expanduser().resolve())))
            except OSError:
                continue

    current = abs_unnormalized
    visited = 0
    while visited < 256:
        visited += 1
        cur_norm = os.path.normcase(str(current))
        if cur_norm in stop_norms:
            break
        try:
            if current.is_symlink() or is_path_junction(current):
                return current
        except OSError:
            return current
        parent = current.parent
        if parent == current:
            break
        current = parent
    return None


def validate_deletion_target(
    path: Path,
    allowed_roots: Sequence[Path] | None = None,
    require_cleanable: bool = True,
    *,
    allow_active_venv: bool = False,
    allow_git_tracked: bool = False,
    allow_in_use: bool = False,
    allow_unverified: bool = False,
    allow_locked: bool = False,
    expected_max_mtime: float | None = None,
    custom_rules: Sequence[CustomRule] = (),
) -> tuple[bool, str | None]:
    """Validate that path is safe to delete and within allowed cleanup boundaries."""
    try:
        if path.is_symlink() or is_path_junction(path):
            return False, "Refusing to delete symlink or NTFS junction."
    except OSError as exc:
        return False, str(exc)

    bad_ancestor = _find_symlink_or_junction_in_ancestors(path, allowed_roots=allowed_roots)
    if bad_ancestor is not None:
        return False, f"Refusing to delete through symlink or NTFS junction ancestor: {bad_ancestor}"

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

    if require_cleanable and not is_cleanable_folder(
        resolved, strict_markers=not allow_unverified, custom_rules=custom_rules
    ):
        return False, f"Path is not a recognized cleanable folder: {resolved}"

    is_custom = require_cleanable and str(
        classify_folder(resolved, strict_markers=not allow_unverified, custom_rules=custom_rules)
    ).startswith("custom:")
    if require_cleanable and not allow_locked and not is_custom:
        lock_reason = find_lock_reason(
            resolved,
            git_root=None if allow_git_tracked else _find_git_root(resolved, {}),
            artifact_names=ARTIFACT_NAMES,
        )
        if lock_reason is not None:
            return False, f"Locked: {lock_reason}"

    if (
        not allow_git_tracked
        and resolved.name in _GIT_GUARD_SENSITIVE_NAMES
        and has_git_tracked_files(resolved)
    ):
        return False, f"Refusing to delete directory containing Git-tracked files: {resolved}"

    if not allow_in_use:
        in_use, in_use_reason = detect_directory_in_use(resolved)
        if in_use:
            return False, f"Refusing to delete directory currently in use: {in_use_reason}"

    if expected_max_mtime is not None:
        try:
            current_mtime = os.lstat(resolved).st_mtime
            if current_mtime > expected_max_mtime + 1.0:
                return False, f"Directory was modified after scan started (TOCTOU guard): {resolved}"
        except OSError as exc:
            return False, str(exc)

    return True, None


def move_to_trash(path: Path) -> None:
    """Move a validated directory to the OS Recycle Bin / Trash safely."""
    target = (
        to_extended_path(path, force=len(str(path)) >= 240)
        if (os.name == "nt" or sys.platform == "win32")
        else str(path)
    )
    send2trash(target)


def _utc_now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def _free_on(probe: Path) -> int:
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return 0


def _free_bytes(paths: Sequence[Path]) -> dict[int, tuple[Path, int]]:
    """Free space on every volume the paths live on, keyed by device."""
    volumes: dict[int, tuple[Path, int]] = {}
    for path in paths:
        try:
            volumes.setdefault(path.parent.stat().st_dev, (path.parent, _free_on(path.parent)))
        except OSError:
            continue
    return volumes


def delete_folders(
    paths: Sequence[Path],
    allowed_roots: Sequence[Path] | None = None,
    sizes: Mapping[Path, int] | None = None,
    require_cleanable: bool = True,
    dry_run: bool = False,
    use_trash: bool | None = None,
    mode: CleanMode | None = None,
    allow_active_venv: bool = False,
    allow_git_tracked: bool = False,
    allow_in_use: bool = False,
    allow_unverified: bool = False,
    allow_locked: bool = False,
    command: str = "clean",
    expected_max_mtimes: Mapping[Path, float] | None = None,
    custom_rules: Sequence[CustomRule] = (),
    on_progress: Callable[[Path, int, int], None] | None = None,
) -> DeleteResult:
    """Revalidate each directory, then hold, trash or delete it.

    Without `mode`, `use_trash` decides: True is the OS Trash, False is permanent, and None is the
    holding area that `devsweep undo` can reverse.
    """
    if mode is None:
        if use_trash is None:
            mode = CleanMode.HOLD
        else:
            mode = CleanMode.TRASH if use_trash else CleanMode.PERMANENT
    result = DeleteResult(used_trash=mode is CleanMode.TRASH, dry_run=dry_run, mode=mode)
    hold: Hold | None = None
    free_before = _free_bytes(paths) if mode is CleanMode.PERMANENT and not dry_run else {}
    total = len(paths)
    normalized_sizes: dict[Path, int] = (
        {_normalize_path(k): v for k, v in sizes.items()} if sizes is not None else {}
    )
    normalized_mtimes: dict[Path, float] = (
        {_normalize_path(k): v for k, v in expected_max_mtimes.items()}
        if expected_max_mtimes is not None
        else {}
    )

    for index, raw_path in enumerate(paths, start=1):
        if on_progress is not None:
            on_progress(raw_path, index, total)

        try:
            norm_lookup = _normalize_path(raw_path)
            expected_mtime = normalized_mtimes.get(norm_lookup)
        except OSError:
            expected_mtime = None

        is_valid, reason = validate_deletion_target(
            raw_path,
            allowed_roots=allowed_roots,
            require_cleanable=require_cleanable,
            allow_active_venv=allow_active_venv,
            allow_git_tracked=allow_git_tracked,
            allow_in_use=allow_in_use,
            allow_unverified=allow_unverified,
            allow_locked=allow_locked,
            expected_max_mtime=expected_mtime,
            custom_rules=custom_rules,
        )
        if not is_valid:
            msg = reason or "Validation failed"
            result.skipped.append((raw_path, msg))
            result.records.append(
                CleanupItemRecord(
                    path=str(raw_path),
                    size_bytes=0,
                    risk_level=RiskLevel.PROTECTED.value,
                    action="skipped",
                    outcome="skipped",
                    restorable=False,
                    timestamp=_utc_now_iso(),
                    error=msg,
                )
            )
            continue

        resolved = raw_path.expanduser().resolve()
        norm_key = _normalize_path(resolved)
        folder_size = normalized_sizes.get(norm_key)
        if folder_size is None:
            folder_size = calculate_dir_size(resolved)

        folder_type = (
            classify_folder(
                resolved, strict_markers=not allow_unverified, custom_rules=custom_rules
            )
            or FolderType.OTHER
        )
        assessment = classify_folder_risk(
            folder_type,
            custom_rules=custom_rules,
            folder_name=resolved.name,
        )

        if dry_run:
            action_msg = {
                CleanMode.PERMANENT: "Dry run - no files deleted",
                CleanMode.TRASH: "Dry run - no files moved to Trash",
                CleanMode.HOLD: "Dry run - no files moved",
            }[mode]
            result.skipped.append((raw_path, action_msg))
            result.records.append(
                CleanupItemRecord(
                    path=str(resolved),
                    size_bytes=folder_size,
                    risk_level=assessment.level.value,
                    action="dry_run",
                    outcome="skipped",
                    restorable=False,
                    timestamp=_utc_now_iso(),
                    error=action_msg,
                )
            )
            continue

        # Final micro-window TOCTOU check right before filesystem mutation.
        if raw_path.is_symlink() or is_path_junction(raw_path) or resolved.is_symlink():
            msg = "Refusing to delete: target became a symlink or NTFS junction before removal."
            result.skipped.append((raw_path, msg))
            result.records.append(
                CleanupItemRecord(
                    path=str(raw_path),
                    size_bytes=folder_size,
                    risk_level=RiskLevel.PROTECTED.value,
                    action="skipped",
                    outcome="skipped",
                    restorable=False,
                    timestamp=_utc_now_iso(),
                    error=msg,
                )
            )
            continue

        action_name = {
            CleanMode.HOLD: "hold",
            CleanMode.TRASH: "trash",
            CleanMode.PERMANENT: "permanent_delete",
        }[mode]
        try:
            if mode is CleanMode.HOLD:
                if hold is None:
                    hold = new_hold(command)
                kind = folder_type.value if isinstance(folder_type, FolderType) else str(folder_type)
                hold_item(hold, resolved, size_bytes=folder_size, kind=kind)
                result.hold_id = hold.hold_id
            elif mode is CleanMode.TRASH:
                move_to_trash(resolved)
            else:
                safe_rmtree(resolved)
        except (PermissionError, OSError, RuntimeError) as exc:
            err_msg = str(exc)
            result.failed.append((raw_path, err_msg))
            result.records.append(
                CleanupItemRecord(
                    path=str(resolved),
                    size_bytes=folder_size,
                    risk_level=assessment.level.value,
                    action=action_name,
                    outcome="failed",
                    restorable=False,
                    timestamp=_utc_now_iso(),
                    error=err_msg,
                )
            )
            continue

        result.deleted.append(raw_path)
        result.freed_bytes += folder_size
        result.records.append(
            CleanupItemRecord(
                path=str(resolved),
                size_bytes=folder_size,
                risk_level=assessment.level.value,
                action=action_name,
                outcome="cleaned",
                restorable=mode is not CleanMode.PERMANENT,
                timestamp=_utc_now_iso(),
                error=None,
            )
        )

    if free_before and result.deleted:
        result.disk_freed_bytes = sum(
            max(0, _free_on(probe) - before) for probe, before in free_before.values()
        )
    return result
