"""Directory scanning and cleanable folder classification logic."""

import os
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from pathlib import Path

from devsweep.ignore import (
    DEFAULT_IGNORE_PATTERNS,
    IgnoreMatcher,
    build_ignore_matcher,
)
from devsweep.models import FolderType, ScanResult, ScanSummary
from devsweep.utils import is_entry_link, is_path_junction, resolve_user_path

DEFAULT_IGNORED_DIRS: frozenset[str] = frozenset(DEFAULT_IGNORE_PATTERNS)

# Lowercase directory names commonly holding developer workspaces inside $HOME.
COMMON_PROJECT_DIR_NAMES: frozenset[str] = frozenset({
    "projects",
    "workspace",
    "workspaces",
    "work",
    "dev",
    "development",
    "src",
    "code",
    "repos",
    "repositories",
    "github",
    "gitlab",
    "desktop",
    "documents",
})

# Heavy OS/system folders inside $HOME skipped when falling back to scanning $HOME directly.
HOME_FALLBACK_EXCLUDES: tuple[str, ...] = (
    "AppData",
    "Application Data",
    "Library",
    ".Trash",
    ".cache",
    ".local",
    "OneDrive",
    "$RECYCLE.BIN",
    "System Volume Information",
)

_CLEANABLE_FOLDER_MAP: dict[str, FolderType] = {
    "node_modules": FolderType.NODE_MODULES,
    ".venv": FolderType.VENV,
    "venv": FolderType.VENV,
    "target": FolderType.RUST_TARGET,
    "dist": FolderType.DIST,
    "build": FolderType.BUILD,
    "__pycache__": FolderType.PYCACHE,
    ".next": FolderType.NEXT,
    ".nuxt": FolderType.NUXT,
    "coverage": FolderType.COVERAGE,
    ".pytest_cache": FolderType.PYTEST_CACHE,
    ".gradle": FolderType.GRADLE,
    ".turbo": FolderType.TURBO,
    ".parcel-cache": FolderType.PARCEL_CACHE,
    ".mypy_cache": FolderType.MYPY_CACHE,
    ".ruff_cache": FolderType.RUFF_CACHE,
}

SUPPORTED_FOLDER_TYPES: tuple[FolderType, ...] = (
    FolderType.NODE_MODULES,
    FolderType.VENV,
    FolderType.RUST_TARGET,
    FolderType.DIST,
    FolderType.BUILD,
    FolderType.PYCACHE,
    FolderType.NEXT,
    FolderType.NUXT,
    FolderType.COVERAGE,
    FolderType.PYTEST_CACHE,
    FolderType.GRADLE,
    FolderType.TURBO,
    FolderType.PARCEL_CACHE,
    FolderType.MYPY_CACHE,
    FolderType.RUFF_CACHE,
)

_FOLDER_TYPE_ALIASES: dict[str, FolderType] = {
    **{ft.value.lower(): ft for ft in SUPPORTED_FOLDER_TYPES},
    **{name.lower(): ft for name, ft in _CLEANABLE_FOLDER_MAP.items()},
    "rust_target": FolderType.RUST_TARGET,
    "pycache": FolderType.PYCACHE,
    "next": FolderType.NEXT,
    "nuxt": FolderType.NUXT,
    "pytest_cache": FolderType.PYTEST_CACHE,
    "gradle": FolderType.GRADLE,
    "turbo": FolderType.TURBO,
    "parcel-cache": FolderType.PARCEL_CACHE,
    "parcel_cache": FolderType.PARCEL_CACHE,
    "mypy_cache": FolderType.MYPY_CACHE,
    "ruff_cache": FolderType.RUFF_CACHE,
}


def parse_folder_types(raw_types: Sequence[str] | None) -> set[FolderType] | None:
    """Parse CLI `--type` values (repeatable or comma-separated) into a set of FolderType."""
    if not raw_types:
        return None

    parsed: set[FolderType] = set()
    invalid: list[str] = []

    for raw_item in raw_types:
        for token in raw_item.split(","):
            cleaned = token.strip()
            if not cleaned:
                continue
            matched = _FOLDER_TYPE_ALIASES.get(cleaned.lower())
            if matched is None:
                invalid.append(cleaned)
            else:
                parsed.add(matched)

    if invalid:
        supported_list = ", ".join(ft.value for ft in SUPPORTED_FOLDER_TYPES)
        bad_str = ", ".join(invalid)
        raise ValueError(
            f"Unknown folder type(s): {bad_str}. Supported types: {supported_list}"
        )

    return parsed or None

_VENV_MARKERS: tuple[tuple[str, ...], ...] = (
    ("pyvenv.cfg",),
    ("Scripts", "python.exe"),
    ("Scripts", "activate"),
    ("Scripts", "Activate.ps1"),
    ("bin", "python"),
    ("bin", "python3"),
    ("bin", "activate"),
)


def _has_virtualenv_marker(path: Path) -> bool:
    """Return True if path contains standard Python virtualenv marker files."""
    for parts in _VENV_MARKERS:
        try:
            if path.joinpath(*parts).is_file():
                return True
        except OSError:
            continue
    return False


def classify_folder(path: Path) -> FolderType | None:
    """Return the FolderType for a cleanable directory, or None if not cleanable."""
    try:
        if not path.is_dir() or path.is_symlink() or is_path_junction(path):
            return None
    except OSError:
        return None

    name = path.name
    if name in _CLEANABLE_FOLDER_MAP:
        return _CLEANABLE_FOLDER_MAP[name]

    # Guard against matching plain config folders named `.env` unless it is a virtualenv.
    if name == ".env" and _has_virtualenv_marker(path):
        return FolderType.VENV

    return None


def _classify_dir_entry(entry: os.DirEntry[str]) -> FolderType | None:
    """Fast-path classification using DirEntry.name to avoid redundant syscalls."""
    name = entry.name
    folder_type = _CLEANABLE_FOLDER_MAP.get(name)
    if folder_type is not None:
        return folder_type

    if name == ".env" and _has_virtualenv_marker(Path(entry.path)):
        return FolderType.VENV

    return None


def is_cleanable_folder(path: Path) -> bool:
    """Return True if path is a recognized cleanable developer directory."""
    return classify_folder(path) is not None


def _calculate_dir_size_str(path_str: str) -> int | None:
    """Calculate directory byte size using raw str paths to minimize Path allocations."""
    total_size = 0
    try:
        with os.scandir(path_str) as entries:
            for entry in entries:
                if is_entry_link(entry):
                    continue
                try:
                    # On Windows, DirEntry.stat() reuses cached FindNextFile metadata.
                    if entry.is_file(follow_symlinks=False):
                        total_size += entry.stat(follow_symlinks=False).st_size
                    elif entry.is_dir(follow_symlinks=False):
                        sub_size = _calculate_dir_size_str(entry.path)
                        if sub_size is not None:
                            total_size += sub_size
                except (PermissionError, OSError):
                    continue
    except (PermissionError, OSError):
        return None
    return total_size


def calculate_dir_size(path: Path) -> int:
    """Recursively calculate total byte size of a directory, skipping unreadable entries."""
    size = _calculate_dir_size_str(os.fspath(path))
    return 0 if size is None else size


def _walk_subdirectories(
    dir_path_str: str,
    rel_prefix: str,
    depth: int,
    max_depth: int | None,
    matcher: IgnoreMatcher,
    results: list[ScanResult],
    skipped_errors: list[tuple[Path, str]] | None = None,
    allowed_types: set[FolderType] | None = None,
) -> None:
    """Walk directories in streaming scandir passes with depth and ignore pruning."""
    # Stop descending once max_depth is reached (depth=0 means scan children at depth=1).
    if max_depth is not None and depth >= max_depth:
        return

    try:
        with os.scandir(dir_path_str) as entries:
            for entry in entries:
                if is_entry_link(entry):
                    continue
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue

                    name = entry.name
                    rel_posix = f"{rel_prefix}/{name}" if rel_prefix else name

                    # Prune ignored directories (CLI exclude > .devsweepignore > defaults).
                    if matcher.is_ignored(rel_posix, is_dir=True):
                        continue

                    folder_type = _classify_dir_entry(entry)
                    if folder_type is not None:
                        if allowed_types is None or folder_type in allowed_types:
                            mtime = entry.stat(follow_symlinks=False).st_mtime
                            dir_size = _calculate_dir_size_str(entry.path)
                            if dir_size is None:
                                if skipped_errors is not None:
                                    skipped_errors.append(
                                        (Path(entry.path), "Permission denied")
                                    )
                                continue
                            results.append(
                                ScanResult(
                                    path=Path(entry.path),
                                    size_bytes=dir_size,
                                    folder_type=folder_type,
                                    modified_time=datetime.fromtimestamp(mtime, tz=timezone.utc),
                                )
                            )
                        # Prune traversal inside cleanable folders to prevent double counting.
                        continue

                    _walk_subdirectories(
                        entry.path,
                        rel_posix,
                        depth + 1,
                        max_depth,
                        matcher,
                        results,
                        skipped_errors,
                        allowed_types,
                    )
                except (PermissionError, OSError) as exc:
                    if skipped_errors is not None:
                        skipped_errors.append((Path(entry.path), str(exc)))
                    continue
    except (PermissionError, OSError) as exc:
        if skipped_errors is not None:
            skipped_errors.append((Path(dir_path_str), str(exc)))


def get_smart_home_roots(home_dir: Path | None = None) -> tuple[list[Path], bool]:
    """Return common project directories under $HOME if present, else fallback to [home]."""
    home = (home_dir or Path.home()).expanduser().resolve()
    project_roots: list[Path] = []
    seen: set[str] = set()

    try:
        with os.scandir(home) as entries:
            for entry in entries:
                if is_entry_link(entry):
                    continue
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    if entry.name.lower() in COMMON_PROJECT_DIR_NAMES:
                        resolved = Path(entry.path).resolve()
                        norm_key = os.path.normcase(str(resolved))
                        if norm_key not in seen:
                            seen.add(norm_key)
                            project_roots.append(resolved)
                except (PermissionError, OSError):
                    continue
    except (PermissionError, OSError):
        return [home], False

    if project_roots:
        project_roots.sort(key=lambda p: p.name.lower())
        return project_roots, True
    return [home], False


def expand_scan_roots(
    paths: Sequence[Path],
    smart_home: bool = True,
    home_dir: Path | None = None,
) -> tuple[list[Path], bool]:
    """Expand and deduplicate scan root paths, applying smart home discovery when enabled."""
    home_resolved = (home_dir or Path.home()).expanduser().resolve()
    home_norm = os.path.normcase(str(home_resolved))

    expanded: list[Path] = []
    seen: set[str] = set()
    used_smart_home = False

    for raw_path in paths:
        target = resolve_user_path(raw_path)
        if not target.exists():
            raise FileNotFoundError(f"Directory does not exist: {raw_path}")
        if not target.is_dir():
            raise NotADirectoryError(f"Path is not a directory: {raw_path}")

        if smart_home and os.path.normcase(str(target)) == home_norm:
            home_roots, used_common = get_smart_home_roots(home_resolved)
            used_smart_home = used_common or used_smart_home
            candidates = home_roots
        else:
            candidates = [target]

        for candidate in candidates:
            norm_key = os.path.normcase(str(candidate))
            if norm_key not in seen:
                seen.add(norm_key)
                expanded.append(candidate)

    return expanded, used_smart_home


def scan_directory(
    path: Path,
    *,
    max_depth: int | None = None,
    exclude_patterns: Sequence[str] = (),
    use_default_ignores: bool = True,
    ignore_file: Path | None = None,
    ignore_matcher: IgnoreMatcher | None = None,
    extra_default_ignores: Sequence[str] = (),
    folder_types: set[FolderType] | None = None,
) -> list[ScanResult]:
    """Scan a single directory recursively for cleanable developer folders."""
    if max_depth is not None and max_depth < 0:
        raise ValueError(f"max_depth must be non-negative, got {max_depth}")

    target = path.expanduser()
    if not target.exists():
        raise FileNotFoundError(f"Directory does not exist: {path}")
    if not target.is_dir():
        raise NotADirectoryError(f"Path is not a directory: {path}")

    matcher = ignore_matcher or build_ignore_matcher(
        target,
        cli_excludes=exclude_patterns,
        ignore_file=ignore_file,
        use_default_ignores=use_default_ignores,
        extra_default_patterns=extra_default_ignores,
    )

    results: list[ScanResult] = []
    _walk_subdirectories(
        os.fspath(target),
        "",
        0,
        max_depth,
        matcher,
        results,
        allowed_types=folder_types,
    )
    results.sort(key=lambda item: item.path)
    return results


def scan_paths(
    paths: Sequence[Path],
    *,
    max_depth: int | None = None,
    exclude_patterns: Sequence[str] = (),
    use_default_ignores: bool = True,
    ignore_file: Path | None = None,
    smart_home: bool = True,
    home_dir: Path | None = None,
    on_root_progress: Callable[[Path, int, int], None] | None = None,
    folder_types: set[FolderType] | None = None,
) -> list[ScanResult]:
    """Scan multiple root paths and deduplicate discovered cleanable folders."""
    if max_depth is not None and max_depth < 0:
        raise ValueError(f"max_depth must be non-negative, got {max_depth}")

    if not paths:
        return []

    home_resolved = (home_dir or Path.home()).expanduser().resolve()
    home_norm = os.path.normcase(str(home_resolved))
    roots, used_common_home = expand_scan_roots(
        paths,
        smart_home=smart_home,
        home_dir=home_resolved,
    )

    home_matcher: IgnoreMatcher | None = None
    if used_common_home:
        home_matcher = build_ignore_matcher(
            home_resolved,
            cli_excludes=exclude_patterns,
            ignore_file=ignore_file,
            use_default_ignores=use_default_ignores,
        )

    extra_defaults: tuple[str, ...] = ()
    # When $HOME has no common workspace folders, skip heavy OS directories by default.
    if smart_home and not used_common_home:
        for root in roots:
            if os.path.normcase(str(root)) == home_norm:
                extra_defaults = HOME_FALLBACK_EXCLUDES
                break

    active_roots: list[Path] = []
    for root in roots:
        if home_matcher is not None and home_matcher.is_ignored(root.name, is_dir=True):
            continue
        active_roots.append(root)

    results: list[ScanResult] = []
    seen_items: set[str] = set()
    total_roots = len(active_roots)
    for idx, root in enumerate(active_roots, start=1):
        if on_root_progress is not None:
            on_root_progress(root, idx, total_roots)

        for item in scan_directory(
            root,
            max_depth=max_depth,
            exclude_patterns=exclude_patterns,
            use_default_ignores=use_default_ignores,
            ignore_file=ignore_file,
            extra_default_ignores=extra_defaults,
            folder_types=folder_types,
        ):
            norm_key = os.path.normcase(str(item.path.resolve()))
            if norm_key not in seen_items:
                seen_items.add(norm_key)
                results.append(item)

    results.sort(key=lambda item: item.path)
    return results


def calculate_total_size(results: Sequence[ScanResult]) -> int:
    """Return the sum of size_bytes across the given ScanResult items."""
    return sum(item.size_bytes for item in results)



def filter_by_min_size(
    results: Sequence[ScanResult], min_size_bytes: int | None
) -> list[ScanResult]:
    """Return only results whose size is at least min_size_bytes (all if None)."""
    if min_size_bytes is None:
        return list(results)
    return [item for item in results if item.size_bytes >= min_size_bytes]


def summarize_scan(
    results: list[ScanResult],
    skipped_errors: list[tuple[Path, str]] | None = None,
) -> ScanSummary:
    """Build a ScanSummary from scanned results."""
    return ScanSummary(
        total_size=calculate_total_size(results),
        items=results,
        skipped_errors=skipped_errors if skipped_errors is not None else [],
    )
