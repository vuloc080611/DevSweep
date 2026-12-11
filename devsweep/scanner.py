"""Directory scanning, project-marker heuristics, Git-tracked guard, and parallel sizing."""

import os
import shutil
import subprocess
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from devsweep.ignore import (
    DEFAULT_IGNORE_PATTERNS,
    IgnoreMatcher,
    build_ignore_matcher,
)
from devsweep.models import FolderType, ScanResult, ScanSummary
from devsweep.utils import is_entry_link, is_path_junction, resolve_user_path, to_extended_path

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
    ".svelte-kit": FolderType.SVELTE_KIT,
    ".astro": FolderType.ASTRO,
    ".vite": FolderType.VITE,
    ".angular": FolderType.ANGULAR,
    ".expo": FolderType.EXPO,
    "coverage": FolderType.COVERAGE,
    ".pytest_cache": FolderType.PYTEST_CACHE,
    ".gradle": FolderType.GRADLE,
    ".turbo": FolderType.TURBO,
    ".parcel-cache": FolderType.PARCEL_CACHE,
    ".mypy_cache": FolderType.MYPY_CACHE,
    ".ruff_cache": FolderType.RUFF_CACHE,
    ".tox": FolderType.TOX,
    ".nox": FolderType.NOX,
    ".hypothesis": FolderType.HYPOTHESIS,
    ".dart_tool": FolderType.DART_TOOL,
    ".terraform": FolderType.TERRAFORM,
}

# Ambiguous names that ALWAYS require sibling project markers before being classified.
_ALWAYS_MARKER_REQUIRED: dict[str, tuple[FolderType, tuple[str, ...]]] = {
    "bin": (FolderType.DOTNET_BIN, ("*.csproj", "*.fsproj", "*.vbproj")),
    "obj": (FolderType.DOTNET_OBJ, ("*.csproj", "*.fsproj", "*.vbproj")),
    "out": (FolderType.OUT, ("next.config.*", "package.json", "tsconfig.json")),
}

# Optional marker rules used to compute `marker_verified` and enforce `--strict-markers`.
_PROJECT_MARKERS_BY_NAME: dict[str, tuple[str, ...]] = {
    "target": ("Cargo.toml", "pom.xml", "build.sbt"),
    "build": (
        "package.json",
        "pyproject.toml",
        "setup.py",
        "build.gradle",
        "build.gradle.kts",
        "CMakeLists.txt",
        "Makefile",
        "pubspec.yaml",
        "tsconfig.json",
    ),
    "dist": ("package.json", "pyproject.toml", "setup.py", "tsconfig.json", "Cargo.toml"),
    "coverage": (
        "package.json",
        "pyproject.toml",
        "pytest.ini",
        "setup.cfg",
        "jest.config.*",
        "vitest.config.*",
    ),
    "bin": ("*.csproj", "*.fsproj", "*.vbproj"),
    "obj": ("*.csproj", "*.fsproj", "*.vbproj"),
    "out": ("next.config.*", "package.json", "tsconfig.json"),
}

# Generic directory names checked against Git tracked files so source folders are never deleted.
_GIT_GUARD_SENSITIVE_NAMES: frozenset[str] = frozenset({
    "build",
    "dist",
    "out",
    "target",
    "coverage",
    "bin",
    "obj",
})

SUPPORTED_FOLDER_TYPES: tuple[FolderType, ...] = (
    FolderType.NODE_MODULES,
    FolderType.VENV,
    FolderType.RUST_TARGET,
    FolderType.DIST,
    FolderType.BUILD,
    FolderType.OUT,
    FolderType.PYCACHE,
    FolderType.NEXT,
    FolderType.NUXT,
    FolderType.SVELTE_KIT,
    FolderType.ASTRO,
    FolderType.VITE,
    FolderType.ANGULAR,
    FolderType.EXPO,
    FolderType.COVERAGE,
    FolderType.PYTEST_CACHE,
    FolderType.GRADLE,
    FolderType.TURBO,
    FolderType.PARCEL_CACHE,
    FolderType.MYPY_CACHE,
    FolderType.RUFF_CACHE,
    FolderType.TOX,
    FolderType.NOX,
    FolderType.HYPOTHESIS,
    FolderType.DART_TOOL,
    FolderType.TERRAFORM,
    FolderType.DOTNET_BIN,
    FolderType.DOTNET_OBJ,
)

_FOLDER_TYPE_ALIASES: dict[str, FolderType] = {
    **{ft.value.lower(): ft for ft in SUPPORTED_FOLDER_TYPES},
    **{name.lower(): ft for name, ft in _CLEANABLE_FOLDER_MAP.items()},
    "rust_target": FolderType.RUST_TARGET,
    "pycache": FolderType.PYCACHE,
    "next": FolderType.NEXT,
    "nuxt": FolderType.NUXT,
    "svelte-kit": FolderType.SVELTE_KIT,
    "svelte_kit": FolderType.SVELTE_KIT,
    "sveltekit": FolderType.SVELTE_KIT,
    "astro": FolderType.ASTRO,
    "vite": FolderType.VITE,
    "angular": FolderType.ANGULAR,
    "expo": FolderType.EXPO,
    "pytest_cache": FolderType.PYTEST_CACHE,
    "gradle": FolderType.GRADLE,
    "turbo": FolderType.TURBO,
    "parcel-cache": FolderType.PARCEL_CACHE,
    "parcel_cache": FolderType.PARCEL_CACHE,
    "mypy_cache": FolderType.MYPY_CACHE,
    "ruff_cache": FolderType.RUFF_CACHE,
    "tox": FolderType.TOX,
    "nox": FolderType.NOX,
    "hypothesis": FolderType.HYPOTHESIS,
    "dart_tool": FolderType.DART_TOOL,
    "dart": FolderType.DART_TOOL,
    "terraform": FolderType.TERRAFORM,
    "dotnet_bin": FolderType.DOTNET_BIN,
    "dotnet_obj": FolderType.DOTNET_OBJ,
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


def has_sibling_marker(folder_path: Path, patterns: Sequence[str]) -> bool:
    """Return True if folder_path's parent directory contains any matching project marker file."""
    parent = folder_path.parent
    try:
        with os.scandir(parent) as entries:
            sibling_names = [e.name for e in entries if not is_entry_link(e)]
    except OSError:
        return False

    for pattern in patterns:
        if "*" in pattern:
            prefix, _, suffix = pattern.partition("*")
            for name in sibling_names:
                if name.startswith(prefix) and name.endswith(suffix):
                    return True
        elif pattern in sibling_names:
            return True
    return False


def _find_git_root(path: Path, cache: dict[str, Path | None]) -> Path | None:
    """Locate nearest ancestor directory containing `.git`, memoized per directory."""
    visited: list[str] = []
    current = path.parent
    while True:
        key = os.path.normcase(str(current))
        if key in cache:
            found = cache[key]
            for v in visited:
                cache[v] = found
            return found

        visited.append(key)
        try:
            if (current / ".git").exists():
                for v in visited:
                    cache[v] = current
                return current
        except OSError:
            pass

        if current.parent == current:
            for v in visited:
                cache[v] = None
            return None
        current = current.parent


def has_git_tracked_files(folder: Path, git_root_cache: dict[str, Path | None] | None = None) -> bool:
    """Return True if `folder` lies inside a Git repository and contains git-tracked files."""
    cache = git_root_cache if git_root_cache is not None else {}
    git_root = _find_git_root(folder, cache)
    if git_root is None:
        return False

    if shutil.which("git") is None:
        return False

    try:
        rel_posix = folder.resolve().relative_to(git_root.resolve()).as_posix()
    except (ValueError, OSError):
        return False

    try:
        completed = subprocess.run(
            ["git", "-C", str(git_root), "ls-files", "--", rel_posix],
            capture_output=True,
            text=True,
            check=False,
            timeout=2,
        )
    except (subprocess.TimeoutExpired, OSError):
        return False

    return completed.returncode == 0 and bool(completed.stdout.strip())


def _get_project_activity_time(folder: Path, fallback_mtime: float) -> datetime:
    """Estimate when the parent project was last touched using git index or sibling files."""
    parent = folder.parent
    latest = fallback_mtime

    for git_hint in (parent / ".git" / "index", parent / ".git" / "HEAD"):
        try:
            if git_hint.is_file():
                latest = max(latest, git_hint.stat().st_mtime)
        except OSError:
            pass

    try:
        with os.scandir(parent) as entries:
            for entry in entries:
                if is_entry_link(entry):
                    continue
                try:
                    if entry.is_file(follow_symlinks=False):
                        latest = max(latest, entry.stat(follow_symlinks=False).st_mtime)
                except OSError:
                    continue
    except OSError:
        pass

    return datetime.fromtimestamp(latest, tz=timezone.utc)


def classify_folder(path: Path, *, strict_markers: bool = False) -> FolderType | None:
    """Return the FolderType for a cleanable directory, or None if not cleanable."""
    try:
        if not path.is_dir() or path.is_symlink() or is_path_junction(path):
            return None
    except OSError:
        return None

    name = path.name
    if name in _ALWAYS_MARKER_REQUIRED:
        folder_type, markers = _ALWAYS_MARKER_REQUIRED[name]
        return folder_type if has_sibling_marker(path, markers) else None

    if name in _CLEANABLE_FOLDER_MAP:
        if (
            strict_markers
            and name in _PROJECT_MARKERS_BY_NAME
            and not has_sibling_marker(path, _PROJECT_MARKERS_BY_NAME[name])
        ):
            return None
        return _CLEANABLE_FOLDER_MAP[name]

    # Guard against matching plain config folders named `.env` unless it is a virtualenv.
    if name == ".env" and _has_virtualenv_marker(path):
        return FolderType.VENV

    return None


def _classify_dir_entry(
    entry: os.DirEntry[str],
    *,
    strict_markers: bool = False,
) -> tuple[FolderType | None, bool]:
    """Fast-path classification returning (folder_type, marker_verified)."""
    name = entry.name
    if name in _ALWAYS_MARKER_REQUIRED:
        folder_type, markers = _ALWAYS_MARKER_REQUIRED[name]
        if has_sibling_marker(Path(entry.path), markers):
            return folder_type, True
        return None, False

    folder_type_opt = _CLEANABLE_FOLDER_MAP.get(name)
    if folder_type_opt is not None:
        if name in _PROJECT_MARKERS_BY_NAME:
            verified = has_sibling_marker(Path(entry.path), _PROJECT_MARKERS_BY_NAME[name])
            if strict_markers and not verified:
                return None, False
            return folder_type_opt, verified
        return folder_type_opt, True

    if name == ".env" and _has_virtualenv_marker(Path(entry.path)):
        return FolderType.VENV, True

    return None, False


def is_cleanable_folder(path: Path, *, strict_markers: bool = False) -> bool:
    """Return True if path is a recognized cleanable developer directory."""
    return classify_folder(path, strict_markers=strict_markers) is not None


def _calculate_dir_size_str(
    path_str: str,
    seen_inodes: set[tuple[int, int]] | None = None,
) -> int | None:
    """Calculate directory byte size with Windows long-path safety and hardlink dedup."""
    inodes = seen_inodes if seen_inodes is not None else set()
    scan_target = to_extended_path(path_str)
    total_size = 0
    try:
        with os.scandir(scan_target) as entries:
            for entry in entries:
                if is_entry_link(entry):
                    continue
                try:
                    if entry.is_file(follow_symlinks=False):
                        st = entry.stat(follow_symlinks=False)
                        # On Windows, DirEntry.stat() uses FindNextFile data where st_ino/st_nlink
                        # are 0; fall back to os.lstat() to obtain real NTFS inode & link counts.
                        if st.st_ino == 0 and (os.name == "nt"):
                            st = os.lstat(entry.path)
                        # Deduplicate hardlinks (e.g. pnpm/uv stores) so reclaimed space is accurate.
                        if st.st_nlink > 1 and st.st_ino != 0:
                            inode_key = (st.st_dev, st.st_ino)
                            if inode_key in inodes:
                                continue
                            inodes.add(inode_key)
                        total_size += st.st_size
                    elif entry.is_dir(follow_symlinks=False):
                        sub_size = _calculate_dir_size_str(entry.path, inodes)
                        if sub_size is not None:
                            total_size += sub_size
                except (PermissionError, OSError):
                    continue
    except (PermissionError, OSError):
        return None
    return total_size


def calculate_dir_size(path: Path) -> int:
    """Recursively calculate total byte size of a directory, skipping unreadable entries."""
    size = _calculate_dir_size_str(os.fspath(path), set())
    return 0 if size is None else size


_Candidate = tuple[Path, FolderType, float, bool]


def _walk_candidates(
    dir_path_str: str,
    rel_prefix: str,
    depth: int,
    max_depth: int | None,
    matcher: IgnoreMatcher,
    candidates: list[_Candidate],
    skipped_errors: list[tuple[Path, str]] | None = None,
    skipped_tracked: list[Path] | None = None,
    allowed_types: set[FolderType] | None = None,
    strict_markers: bool = False,
    skip_git_tracked: bool = True,
    git_root_cache: dict[str, Path | None] | None = None,
) -> None:
    """Walk directories in streaming scandir passes to collect candidate cleanable folders."""
    if max_depth is not None and depth >= max_depth:
        return

    scan_target = to_extended_path(dir_path_str)
    try:
        with os.scandir(scan_target) as entries:
            for entry in entries:
                if is_entry_link(entry):
                    continue
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue

                    name = entry.name
                    rel_posix = f"{rel_prefix}/{name}" if rel_prefix else name

                    if matcher.is_ignored(rel_posix, is_dir=True):
                        continue

                    folder_type, marker_verified = _classify_dir_entry(
                        entry, strict_markers=strict_markers
                    )
                    if folder_type is not None:
                        entry_path = Path(entry.path)
                        if (
                            skip_git_tracked
                            and name in _GIT_GUARD_SENSITIVE_NAMES
                            and has_git_tracked_files(entry_path, git_root_cache)
                        ):
                            if skipped_tracked is not None:
                                skipped_tracked.append(entry_path)
                            # Keep descending in case a git-tracked `build/` contains untracked caches.
                            _walk_candidates(
                                entry.path,
                                rel_posix,
                                depth + 1,
                                max_depth,
                                matcher,
                                candidates,
                                skipped_errors,
                                skipped_tracked,
                                allowed_types,
                                strict_markers,
                                skip_git_tracked,
                                git_root_cache,
                            )
                            continue

                        if allowed_types is None or folder_type in allowed_types:
                            mtime = entry.stat(follow_symlinks=False).st_mtime
                            candidates.append((entry_path, folder_type, mtime, marker_verified))
                        # Prune traversal inside cleanable folders to prevent double counting.
                        continue

                    _walk_candidates(
                        entry.path,
                        rel_posix,
                        depth + 1,
                        max_depth,
                        matcher,
                        candidates,
                        skipped_errors,
                        skipped_tracked,
                        allowed_types,
                        strict_markers,
                        skip_git_tracked,
                        git_root_cache,
                    )
                except (PermissionError, OSError) as exc:
                    if skipped_errors is not None:
                        skipped_errors.append((Path(entry.path), str(exc)))
                    continue
    except (PermissionError, OSError) as exc:
        if skipped_errors is not None:
            skipped_errors.append((Path(dir_path_str), str(exc)))


def _measure_candidate(candidate: _Candidate) -> tuple[ScanResult | None, tuple[Path, str] | None]:
    """Compute byte size and project activity timestamp for one candidate folder."""
    folder_path, folder_type, mtime, marker_verified = candidate
    dir_size = _calculate_dir_size_str(os.fspath(folder_path), set())
    if dir_size is None:
        return None, (folder_path, "Permission denied")

    folder_dt = datetime.fromtimestamp(mtime, tz=timezone.utc)
    project_dt = _get_project_activity_time(folder_path, mtime)
    return (
        ScanResult(
            path=folder_path,
            size_bytes=dir_size,
            folder_type=folder_type,
            modified_time=folder_dt,
            project_modified_time=project_dt,
            marker_verified=marker_verified,
        ),
        None,
    )


def _measure_candidates(
    candidates: list[_Candidate],
    skipped_errors: list[tuple[Path, str]] | None = None,
    *,
    parallel: bool = True,
) -> list[ScanResult]:
    """Measure candidate directory sizes sequentially or across worker threads."""
    if not candidates:
        return []

    results: list[ScanResult] = []
    if parallel and len(candidates) > 1:
        max_workers = min(8, len(candidates), (os.cpu_count() or 2) * 2)
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            measured = list(pool.map(_measure_candidate, candidates))
    else:
        measured = [_measure_candidate(c) for c in candidates]

    for item, err in measured:
        if err is not None:
            if skipped_errors is not None:
                skipped_errors.append(err)
        elif item is not None:
            results.append(item)
    return results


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
    strict_markers: bool = False,
    skip_git_tracked: bool = True,
    skipped_tracked: list[Path] | None = None,
    parallel: bool = True,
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

    candidates: list[_Candidate] = []
    skipped_errors: list[tuple[Path, str]] = []
    git_root_cache: dict[str, Path | None] = {}
    _walk_candidates(
        os.fspath(target),
        "",
        0,
        max_depth,
        matcher,
        candidates,
        skipped_errors=skipped_errors,
        skipped_tracked=skipped_tracked,
        allowed_types=folder_types,
        strict_markers=strict_markers,
        skip_git_tracked=skip_git_tracked,
        git_root_cache=git_root_cache,
    )

    results = _measure_candidates(candidates, skipped_errors=skipped_errors, parallel=parallel)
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
    strict_markers: bool = False,
    skip_git_tracked: bool = True,
    skipped_tracked: list[Path] | None = None,
    parallel: bool = True,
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
            strict_markers=strict_markers,
            skip_git_tracked=skip_git_tracked,
            skipped_tracked=skipped_tracked,
            parallel=parallel,
        ):
            norm_key = os.path.normcase(str(item.path.resolve()))
            if norm_key not in seen_items:
                seen_items.add(norm_key)
                results.append(item)

    results.sort(key=lambda item: item.path)
    return results


def filter_by_min_size(
    results: list[ScanResult],
    min_size_bytes: int | None,
) -> list[ScanResult]:
    """Filter scan results to include only folders with size >= min_size_bytes."""
    if min_size_bytes is None:
        return list(results)
    return [item for item in results if item.size_bytes >= min_size_bytes]


def filter_by_max_size(
    results: list[ScanResult],
    max_size_bytes: int | None,
) -> list[ScanResult]:
    """Filter scan results to include only folders with size <= max_size_bytes."""
    if max_size_bytes is None:
        return list(results)
    return [item for item in results if item.size_bytes <= max_size_bytes]


def filter_by_min_age(
    results: list[ScanResult],
    min_age: timedelta | None,
    *,
    now: datetime | None = None,
) -> list[ScanResult]:
    """Filter scan results to include only projects untouched for at least `min_age`."""
    if min_age is None:
        return list(results)
    cutoff = (now or datetime.now(tz=timezone.utc)) - min_age
    return [item for item in results if item.activity_time <= cutoff]


def filter_out_folder_types(
    results: list[ScanResult],
    excluded_types: set[FolderType] | None,
) -> list[ScanResult]:
    """Exclude scan results matching any folder type in `excluded_types`."""
    if not excluded_types:
        return list(results)
    return [item for item in results if item.folder_type not in excluded_types]


def calculate_total_size(results: Sequence[ScanResult]) -> int:
    """Return the sum of size_bytes across the given ScanResult items."""
    return sum(item.size_bytes for item in results)


def summarize_scan(
    results: list[ScanResult],
    skipped_errors: list[tuple[Path, str]] | None = None,
    skipped_tracked: list[Path] | None = None,
) -> ScanSummary:
    """Build a ScanSummary from scanned results."""
    return ScanSummary(
        total_size=calculate_total_size(results),
        items=results,
        skipped_errors=skipped_errors if skipped_errors is not None else [],
        skipped_tracked=skipped_tracked if skipped_tracked is not None else [],
    )
