"""Directory scanning, 42+ stack heuristics, custom rules, Git & active-venv guards."""

import os
import shutil
import sys
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from devsweep.activity import detect_directory_in_use
from devsweep.ignore import (
    DEFAULT_IGNORE_PATTERNS,
    IgnoreMatcher,
    build_ignore_matcher,
)
from devsweep.models import CustomRule, FolderType, ScanResult, ScanSummary
from devsweep.rebuild import describe_rebuild
from devsweep.risk import classify_folder_risk
from devsweep.safety import HOLD_DIR_NAME, find_lock_reason, iter_files, locked_location, run_git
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
    ".nx": FolderType.NX,
    ".docusaurus": FolderType.DOCUSAURUS,
    "storybook-static": FolderType.STORYBOOK,
    "playwright-report": FolderType.PLAYWRIGHT_REPORT,
    "test-results": FolderType.TEST_RESULTS,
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
    ".zig-cache": FolderType.ZIG_CACHE,
    ".stack-work": FolderType.HASKELL_STACK,
    "dist-newstyle": FolderType.HASKELL_DIST,
    "cdk.out": FolderType.CDK_OUT,
    ".aws-sam": FolderType.AWS_SAM,
    ".serverless": FolderType.SERVERLESS,
}

# Ambiguous names that ALWAYS require sibling project markers before being classified.
_ALWAYS_MARKER_REQUIRED: dict[str, tuple[FolderType, tuple[str, ...]]] = {
    "bin": (FolderType.DOTNET_BIN, ("*.csproj", "*.fsproj", "*.vbproj")),
    "obj": (FolderType.DOTNET_OBJ, ("*.csproj", "*.fsproj", "*.vbproj")),
    "out": (FolderType.OUT, ("next.config.*", "package.json", "tsconfig.json")),
    "zig-out": (FolderType.ZIG_OUT, ("build.zig",)),
    "_build": (FolderType.ELIXIR_BUILD, ("mix.exs",)),
    "deps": (FolderType.ELIXIR_DEPS, ("mix.exs",)),
    "cmake-build-debug": (FolderType.CMAKE_BUILD, ("CMakeLists.txt",)),
    "cmake-build-release": (FolderType.CMAKE_BUILD, ("CMakeLists.txt",)),
    "cmake-build-relwithdebinfo": (FolderType.CMAKE_BUILD, ("CMakeLists.txt",)),
    "Pods": (FolderType.PODS, ("Podfile",)),
    ".godot": (FolderType.GODOT, ("project.godot",)),
}

_NODE_MARKERS: tuple[str, ...] = ("package.json", "deno.json", "deno.jsonc")
_GRADLE_MARKERS: tuple[str, ...] = (
    "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts", "gradlew",
)

# Files that must sit next to a folder before DevSweep believes the name. Without them the folder is
# only listed with `--no-strict-markers`, as CAUTION. `~/.gradle`, `~/.expo` and `~/.serverless`, for
# example, hold credentials and are nobody's project cache.
_PROJECT_MARKERS_BY_NAME: dict[str, tuple[str, ...]] = {
    "node_modules": _NODE_MARKERS,
    ".next": _NODE_MARKERS,
    ".nuxt": _NODE_MARKERS,
    ".svelte-kit": _NODE_MARKERS,
    ".astro": _NODE_MARKERS,
    ".vite": _NODE_MARKERS,
    ".angular": (*_NODE_MARKERS, "angular.json"),
    ".expo": _NODE_MARKERS,
    ".nx": (*_NODE_MARKERS, "nx.json"),
    ".docusaurus": _NODE_MARKERS,
    ".turbo": _NODE_MARKERS,
    ".parcel-cache": _NODE_MARKERS,
    "storybook-static": _NODE_MARKERS,
    "playwright-report": (*_NODE_MARKERS, "playwright.config.*", "pyproject.toml", "pytest.ini"),
    "test-results": (*_NODE_MARKERS, "playwright.config.*", "pyproject.toml", "pytest.ini"),
    "target": ("Cargo.toml", "pom.xml", "build.sbt"),
    "build": (
        "package.json", "pyproject.toml", "setup.py", "CMakeLists.txt", "Makefile", "meson.build",
        "pubspec.yaml", "tsconfig.json", *_GRADLE_MARKERS,
    ),
    "dist": ("package.json", "pyproject.toml", "setup.py", "tsconfig.json", "Cargo.toml"),
    "coverage": (
        "package.json", "pyproject.toml", "pytest.ini", "setup.cfg", "setup.py", "jest.config.*",
        "vitest.config.*", "pubspec.yaml", "Gemfile", "composer.json",
    ),
    ".gradle": _GRADLE_MARKERS,
    ".tox": ("tox.ini", "pyproject.toml", "setup.cfg", "setup.py"),
    ".nox": ("noxfile.py",),
    ".dart_tool": ("pubspec.yaml",),
    ".terraform": ("*.tf", "*.tf.json", "terragrunt.hcl"),
    ".zig-cache": ("build.zig",),
    ".stack-work": ("stack.yaml", "package.yaml", "*.cabal"),
    "dist-newstyle": ("*.cabal", "cabal.project"),
    "cdk.out": ("cdk.json",),
    ".aws-sam": ("template.yaml", "template.yml", "samconfig.toml"),
    ".serverless": ("serverless.*",),
    **{name: markers for name, (_, markers) in _ALWAYS_MARKER_REQUIRED.items()},
}

ARTIFACT_NAMES: frozenset[str] = frozenset({*_CLEANABLE_FOLDER_MAP, *_ALWAYS_MARKER_REQUIRED})

# Generic directory names checked against Git tracked files so source folders are never deleted.
_GIT_GUARD_SENSITIVE_NAMES: frozenset[str] = frozenset({
    "build",
    "dist",
    "out",
    "target",
    "coverage",
    "bin",
    "obj",
    "deps",
    "_build",
    "Pods",
    "cdk.out",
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
    FolderType.NX,
    FolderType.DOCUSAURUS,
    FolderType.STORYBOOK,
    FolderType.PLAYWRIGHT_REPORT,
    FolderType.TEST_RESULTS,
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
    FolderType.ZIG_CACHE,
    FolderType.ZIG_OUT,
    FolderType.ELIXIR_BUILD,
    FolderType.ELIXIR_DEPS,
    FolderType.HASKELL_STACK,
    FolderType.HASKELL_DIST,
    FolderType.CMAKE_BUILD,
    FolderType.PODS,
    FolderType.GODOT,
    FolderType.CDK_OUT,
    FolderType.AWS_SAM,
    FolderType.SERVERLESS,
    FolderType.CUSTOM,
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
    "nx": FolderType.NX,
    "docusaurus": FolderType.DOCUSAURUS,
    "storybook": FolderType.STORYBOOK,
    "playwright": FolderType.PLAYWRIGHT_REPORT,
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
    "zig": FolderType.ZIG_CACHE,
    "elixir": FolderType.ELIXIR_BUILD,
    "haskell": FolderType.HASKELL_STACK,
    "stack": FolderType.HASKELL_STACK,
    "cabal": FolderType.HASKELL_DIST,
    "cmake": FolderType.CMAKE_BUILD,
    "pods": FolderType.PODS,
    "godot": FolderType.GODOT,
    "cdk": FolderType.CDK_OUT,
    "sam": FolderType.AWS_SAM,
    "serverless": FolderType.SERVERLESS,
    "custom": FolderType.CUSTOM,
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


def get_active_venv_paths() -> list[Path]:
    """Return resolved paths of currently active Python virtualenvs / Conda envs."""
    candidates: list[Path] = []
    for env_key in ("VIRTUAL_ENV", "CONDA_PREFIX"):
        raw = os.environ.get(env_key)
        if raw:
            candidates.append(Path(raw))

    if sys.prefix and sys.base_prefix and os.path.normcase(sys.prefix) != os.path.normcase(
        sys.base_prefix
    ):
        candidates.append(Path(sys.prefix))

    resolved: list[Path] = []
    seen: set[str] = set()
    for cand in candidates:
        try:
            real = cand.expanduser().resolve()
            norm = os.path.normcase(str(real))
            if norm not in seen:
                seen.add(norm)
                resolved.append(real)
        except OSError:
            continue
    return resolved


def is_active_virtualenv(path: Path, active_venvs: Sequence[Path] | None = None) -> bool:
    """Return True if `path` matches or contains the currently active Python virtualenv."""
    venvs = list(active_venvs) if active_venvs is not None else get_active_venv_paths()
    if not venvs:
        return False
    try:
        norm_target = Path(os.path.normcase(str(path.expanduser().resolve())))
    except OSError:
        return False

    for venv in venvs:
        try:
            norm_venv = Path(os.path.normcase(str(venv.expanduser().resolve())))
        except OSError:
            continue
        if norm_target == norm_venv or norm_venv.is_relative_to(norm_target):
            return True
    return False


_VENV_NAMES: frozenset[str] = frozenset({".venv", "venv"})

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


def _match_custom_rules(
    folder_path: Path,
    custom_rules: Sequence[CustomRule],
) -> tuple[FolderType | str | None, bool]:
    """Check whether `folder_path` matches any user-defined `[[custom_rules]]` entry."""
    name = folder_path.name
    for rule in custom_rules:
        if name in rule.dirs:
            if rule.markers and not has_sibling_marker(folder_path, rule.markers):
                continue
            return f"custom:{rule.name}", True
    return None, False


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


def has_git_tracked_files(
    folder: Path, git_root_cache: dict[str, Path | None] | None = None
) -> bool:
    """Return True if `folder` lies inside a Git repository and contains git-tracked files."""
    cache = git_root_cache if git_root_cache is not None else {}
    git_root = _find_git_root(folder, cache)
    if git_root is None:
        return False
    try:
        rel_posix = folder.resolve().relative_to(git_root.resolve()).as_posix()
    except (ValueError, OSError):
        return False

    # Without an answer from Git, assume the folder is source code.
    completed = run_git(git_root, "ls-files", "--", rel_posix)
    return completed is None or completed.returncode != 0 or bool(completed.stdout.strip())


def is_git_repo_dirty(
    folder: Path,
    git_root_cache: dict[str, Path | None] | None = None,
    dirty_cache: dict[str, bool] | None = None,
) -> bool:
    """Return True if `folder` belongs to a Git repository with uncommitted changes."""
    root_cache = git_root_cache if git_root_cache is not None else {}
    d_cache = dirty_cache if dirty_cache is not None else {}
    git_root = _find_git_root(folder, root_cache)
    if git_root is None or shutil.which("git") is None:
        return False

    root_key = os.path.normcase(str(git_root))
    if root_key in d_cache:
        return d_cache[root_key]

    completed = run_git(git_root, "status", "--porcelain")
    dirty = completed is None or completed.returncode != 0 or bool(completed.stdout.strip())

    d_cache[root_key] = dirty
    return dirty


def _find_project_root(folder: Path, git_root: Path | None) -> Path:
    """The repository when there is one: a workspace is busy when any of its packages is."""
    return git_root if git_root is not None else folder.parent


def _latest_project_activity(project: Path) -> float:
    """Newest modification time among the project's own files, at any depth, artifacts excluded."""
    latest = 0.0
    for git_hint in (project / ".git" / "index", project / ".git" / "HEAD"):
        try:
            latest = max(latest, git_hint.stat().st_mtime)
        except OSError:
            continue
    for entry in iter_files(project, skip_dirs=ARTIFACT_NAMES | {".git"}):
        try:
            latest = max(latest, entry.stat(follow_symlinks=False).st_mtime)
        except OSError:
            continue
    return latest


def classify_folder(
    path: Path,
    *,
    strict_markers: bool = True,
    custom_rules: Sequence[CustomRule] = (),
) -> FolderType | str | None:
    """Return the FolderType (or custom rule label) for a cleanable directory, else None."""
    try:
        if not path.is_dir() or path.is_symlink() or is_path_junction(path):
            return None
    except OSError:
        return None

    name = path.name
    if name in _ALWAYS_MARKER_REQUIRED:
        folder_type, markers = _ALWAYS_MARKER_REQUIRED[name]
        return folder_type if has_sibling_marker(path, markers) else None

    if name in _VENV_NAMES and not _has_virtualenv_marker(path):
        return None

    if name in _CLEANABLE_FOLDER_MAP:
        if (
            strict_markers
            and name in _PROJECT_MARKERS_BY_NAME
            and not has_sibling_marker(path, _PROJECT_MARKERS_BY_NAME[name])
        ):
            return None
        return _CLEANABLE_FOLDER_MAP[name]

    if name == ".env" and _has_virtualenv_marker(path):
        return FolderType.VENV

    if custom_rules:
        custom_hit, _ = _match_custom_rules(path, custom_rules)
        if custom_hit is not None:
            return custom_hit

    return None


def _classify_dir_entry(
    entry: os.DirEntry[str],
    *,
    strict_markers: bool = True,
    custom_rules: Sequence[CustomRule] = (),
) -> tuple[FolderType | str | None, bool]:
    """Fast-path classification returning (folder_type, marker_verified)."""
    name = entry.name
    entry_path = Path(entry.path)

    if name in _ALWAYS_MARKER_REQUIRED:
        folder_type, markers = _ALWAYS_MARKER_REQUIRED[name]
        if has_sibling_marker(entry_path, markers):
            return folder_type, True
        return None, False

    if name in _VENV_NAMES and not _has_virtualenv_marker(entry_path):
        return None, False

    folder_type_opt = _CLEANABLE_FOLDER_MAP.get(name)
    if folder_type_opt is not None:
        if name in _PROJECT_MARKERS_BY_NAME:
            verified = has_sibling_marker(entry_path, _PROJECT_MARKERS_BY_NAME[name])
            if strict_markers and not verified:
                return None, False
            return folder_type_opt, verified
        return folder_type_opt, True

    if name == ".env" and _has_virtualenv_marker(entry_path):
        return FolderType.VENV, True

    if custom_rules:
        return _match_custom_rules(entry_path, custom_rules)

    return None, False


def is_cleanable_folder(
    path: Path,
    *,
    strict_markers: bool = True,
    custom_rules: Sequence[CustomRule] = (),
) -> bool:
    """Return True if path is a recognized cleanable developer directory."""
    return classify_folder(path, strict_markers=strict_markers, custom_rules=custom_rules) is not None


@dataclass(slots=True)
class DirSize:
    """`apparent` counts every distinct file; `reclaimable` leaves out files linked from elsewhere."""

    apparent: int = 0
    reclaimable: int = 0


def measure_dir(path: Path | str) -> DirSize | None:
    """Measure a directory, or return None when it cannot be read at all.

    pnpm, uv and Bun hard-link packages out of a shared store. Deleting one of those links frees
    nothing, so such a file only counts as reclaimable when every link to it is inside `path`.
    """
    size = DirSize()
    links: dict[tuple[int, int], tuple[int, int, int]] = {}  # inode -> links seen, links total, bytes

    def visit(directory: str) -> bool:
        try:
            with os.scandir(to_extended_path(directory)) as entries:
                for entry in entries:
                    if is_entry_link(entry):
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            visit(entry.path)
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        st = entry.stat(follow_symlinks=False)
                        if st.st_ino == 0 and os.name == "nt":
                            st = os.lstat(entry.path)  # DirEntry leaves link data out on Windows
                    except OSError:
                        continue
                    if st.st_nlink > 1 and st.st_ino != 0:
                        key = (st.st_dev, st.st_ino)
                        seen = links[key][0] if key in links else 0
                        links[key] = (seen + 1, st.st_nlink, st.st_size)
                    else:
                        size.apparent += st.st_size
                        size.reclaimable += st.st_size
        except OSError:
            return False
        return True

    if not visit(os.fspath(path)):
        return None
    for seen, total, file_size in links.values():
        size.apparent += file_size
        if seen >= total:
            size.reclaimable += file_size
    return size


def calculate_dir_size(path: Path) -> int:
    """Return the bytes deleting `path` would give back, skipping unreadable entries."""
    size = measure_dir(path)
    return 0 if size is None else size.reclaimable


_Candidate = tuple[Path, FolderType | str, float, bool]


def _matches_allowed_types(
    folder_type: FolderType | str,
    allowed_types: set[FolderType] | None,
) -> bool:
    if allowed_types is None:
        return True
    if isinstance(folder_type, FolderType):
        return folder_type in allowed_types
    return FolderType.CUSTOM in allowed_types


def _walk_candidates(
    dir_path_str: str,
    rel_prefix: str,
    depth: int,
    max_depth: int | None,
    matcher: IgnoreMatcher,
    candidates: list[_Candidate],
    skipped_errors: list[tuple[Path, str]] | None = None,
    skipped_tracked: list[Path] | None = None,
    skipped_active_venvs: list[Path] | None = None,
    skipped_dirty: list[Path] | None = None,
    allowed_types: set[FolderType] | None = None,
    strict_markers: bool = True,
    skip_git_tracked: bool = True,
    skip_active_venv: bool = True,
    skip_dirty: bool = False,
    custom_rules: Sequence[CustomRule] = (),
    active_venvs: Sequence[Path] = (),
    git_root_cache: dict[str, Path | None] | None = None,
    dirty_cache: dict[str, bool] | None = None,
    skipped_locked: list[tuple[Path, str]] | None = None,
    skip_locked: bool = True,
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
                    if name in {HOLD_DIR_NAME, ".devsweep"}:
                        continue  # Already cleaned, waiting for undo or purge.
                    rel_posix = f"{rel_prefix}/{name}" if rel_prefix else name

                    if matcher.is_ignored(rel_posix, is_dir=True):
                        continue
                    # The root was checked in full; from there on the last few names are enough.
                    if skip_locked and locked_location(Path(*Path(entry.path).parts[-3:])) is not None:
                        continue

                    folder_type, marker_verified = _classify_dir_entry(
                        entry,
                        strict_markers=strict_markers,
                        custom_rules=custom_rules,
                    )
                    if folder_type is not None:
                        entry_path = Path(entry.path)
                        if (
                            skip_active_venv
                            and folder_type == FolderType.VENV
                            and is_active_virtualenv(entry_path, active_venvs)
                        ):
                            if skipped_active_venvs is not None:
                                skipped_active_venvs.append(entry_path)
                            continue

                        if (
                            skip_git_tracked
                            and name in _GIT_GUARD_SENSITIVE_NAMES
                            and has_git_tracked_files(entry_path, git_root_cache)
                        ):
                            if skipped_tracked is not None:
                                skipped_tracked.append(entry_path)
                            _walk_candidates(
                                entry.path,
                                rel_posix,
                                depth + 1,
                                max_depth,
                                matcher,
                                candidates,
                                skipped_errors=skipped_errors,
                                skipped_tracked=skipped_tracked,
                                skipped_active_venvs=skipped_active_venvs,
                                skipped_dirty=skipped_dirty,
                                allowed_types=allowed_types,
                                strict_markers=strict_markers,
                                skip_git_tracked=skip_git_tracked,
                                skip_active_venv=skip_active_venv,
                                skip_dirty=skip_dirty,
                                custom_rules=custom_rules,
                                active_venvs=active_venvs,
                                git_root_cache=git_root_cache,
                                dirty_cache=dirty_cache,
                                skipped_locked=skipped_locked,
                                skip_locked=skip_locked,
                            )
                            continue

                        if skip_dirty and is_git_repo_dirty(
                            entry_path, git_root_cache, dirty_cache
                        ):
                            if skipped_dirty is not None:
                                skipped_dirty.append(entry_path)
                            continue

                        if not _matches_allowed_types(folder_type, allowed_types):
                            continue

                        if skip_locked and not str(folder_type).startswith("custom:"):
                            cache = git_root_cache if git_root_cache is not None else {}
                            lock_reason = find_lock_reason(
                                entry_path,
                                # Asking for tracked folders already means "not in .gitignore".
                                git_root=(
                                    _find_git_root(entry_path, cache) if skip_git_tracked else None
                                ),
                                artifact_names=ARTIFACT_NAMES,
                            )
                            if lock_reason is not None:
                                if skipped_locked is not None:
                                    skipped_locked.append((entry_path, lock_reason))
                                continue

                        mtime = entry.stat(follow_symlinks=False).st_mtime
                        candidates.append((entry_path, folder_type, mtime, marker_verified))
                        continue

                    _walk_candidates(
                        entry.path,
                        rel_posix,
                        depth + 1,
                        max_depth,
                        matcher,
                        candidates,
                        skipped_errors=skipped_errors,
                        skipped_tracked=skipped_tracked,
                        skipped_active_venvs=skipped_active_venvs,
                        skipped_dirty=skipped_dirty,
                        allowed_types=allowed_types,
                        strict_markers=strict_markers,
                        skip_git_tracked=skip_git_tracked,
                        skip_active_venv=skip_active_venv,
                        skip_dirty=skip_dirty,
                        custom_rules=custom_rules,
                        active_venvs=active_venvs,
                        git_root_cache=git_root_cache,
                        dirty_cache=dirty_cache,
                        skipped_locked=skipped_locked,
                        skip_locked=skip_locked,
                    )
                except (PermissionError, OSError) as exc:
                    if skipped_errors is not None:
                        skipped_errors.append((Path(entry.path), str(exc)))
                    continue
    except (PermissionError, OSError) as exc:
        if skipped_errors is not None:
            skipped_errors.append((Path(dir_path_str), str(exc)))


def _measure_candidate(
    candidate: _Candidate,
    custom_rules: Sequence[CustomRule] = (),
    activity_by_project: dict[Path, float] | None = None,
) -> tuple[ScanResult | None, tuple[Path, str] | None]:
    """Compute byte size, activity timestamp, risk tier, and in-use status for one candidate."""
    folder_path, folder_type, mtime, marker_verified = candidate
    dir_size = measure_dir(folder_path)
    if dir_size is None:
        return None, (folder_path, "Permission denied")

    folder_dt = datetime.fromtimestamp(mtime, tz=timezone.utc)
    project = _find_project_root(folder_path, _find_git_root(folder_path, {}))
    activity = activity_by_project if activity_by_project is not None else {}
    if project not in activity:
        activity[project] = _latest_project_activity(project)
    project_dt = datetime.fromtimestamp(max(mtime, activity[project]), tz=timezone.utc)
    rebuild = describe_rebuild(folder_path, folder_type)
    in_use, in_use_reason = detect_directory_in_use(folder_path)
    assessment = classify_folder_risk(
        folder_type,
        marker_verified=marker_verified,
        custom_rules=custom_rules,
        folder_name=folder_path.name,
        in_use=in_use,
        in_use_reason=in_use_reason,
    )
    return (
        ScanResult(
            path=folder_path,
            size_bytes=dir_size.reclaimable,
            folder_type=folder_type,
            modified_time=folder_dt,
            project_modified_time=project_dt,
            marker_verified=marker_verified,
            risk_level=assessment.level,
            risk_reason=assessment.reason,
            in_use=in_use,
            in_use_reason=in_use_reason,
            apparent_bytes=dir_size.apparent,
            rebuild_command=rebuild.command,
            rebuild_note=rebuild.note,
        ),
        None,
    )


def _measure_candidates(
    candidates: list[_Candidate],
    skipped_errors: list[tuple[Path, str]] | None = None,
    *,
    custom_rules: Sequence[CustomRule] = (),
    parallel: bool = True,
) -> list[ScanResult]:
    """Measure candidate directory sizes sequentially or across worker threads."""
    if not candidates:
        return []

    activity_by_project: dict[Path, float] = {}

    def _measure(cand: _Candidate) -> tuple[ScanResult | None, tuple[Path, str] | None]:
        return _measure_candidate(
            cand, custom_rules=custom_rules, activity_by_project=activity_by_project
        )

    results: list[ScanResult] = []
    if parallel and len(candidates) > 1:
        max_workers = min(8, len(candidates), (os.cpu_count() or 2) * 2)
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            measured = list(pool.map(_measure, candidates))
    else:
        measured = [_measure(c) for c in candidates]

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
    strict_markers: bool = True,
    skip_git_tracked: bool = True,
    skip_active_venv: bool = True,
    skip_dirty: bool = False,
    custom_rules: Sequence[CustomRule] = (),
    skipped_tracked: list[Path] | None = None,
    skipped_active_venvs: list[Path] | None = None,
    skipped_dirty: list[Path] | None = None,
    skipped_locked: list[tuple[Path, str]] | None = None,
    skip_locked: bool = True,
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
    dirty_cache: dict[str, bool] = {}
    active_venvs = get_active_venv_paths() if skip_active_venv else []

    if skip_locked:
        root_lock = locked_location(target.resolve())
        if root_lock is not None:
            if skipped_locked is not None:
                skipped_locked.append((target, root_lock))
            return []

    _walk_candidates(
        os.fspath(target),
        "",
        0,
        max_depth,
        matcher,
        candidates,
        skipped_errors=skipped_errors,
        skipped_tracked=skipped_tracked,
        skipped_active_venvs=skipped_active_venvs,
        skipped_dirty=skipped_dirty,
        allowed_types=folder_types,
        strict_markers=strict_markers,
        skip_git_tracked=skip_git_tracked,
        skip_active_venv=skip_active_venv,
        skip_dirty=skip_dirty,
        custom_rules=custom_rules,
        active_venvs=active_venvs,
        git_root_cache=git_root_cache,
        dirty_cache=dirty_cache,
        skipped_locked=skipped_locked,
        skip_locked=skip_locked,
    )

    results = _measure_candidates(
        candidates,
        skipped_errors=skipped_errors,
        custom_rules=custom_rules,
        parallel=parallel,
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
    strict_markers: bool = True,
    skip_git_tracked: bool = True,
    skip_active_venv: bool = True,
    skip_dirty: bool = False,
    custom_rules: Sequence[CustomRule] = (),
    skipped_tracked: list[Path] | None = None,
    skipped_active_venvs: list[Path] | None = None,
    skipped_dirty: list[Path] | None = None,
    skipped_locked: list[tuple[Path, str]] | None = None,
    skip_locked: bool = True,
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
            skip_active_venv=skip_active_venv,
            skip_dirty=skip_dirty,
            custom_rules=custom_rules,
            skipped_tracked=skipped_tracked,
            skipped_active_venvs=skipped_active_venvs,
            skipped_dirty=skipped_dirty,
            skipped_locked=skipped_locked,
            skip_locked=skip_locked,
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


def filter_by_protect_recent(
    results: list[ScanResult],
    protect_recent: timedelta | None,
    *,
    now: datetime | None = None,
) -> list[ScanResult]:
    """Exclude recently touched projects (activity_time > now - protect_recent)."""
    if protect_recent is None:
        return list(results)
    cutoff = (now or datetime.now(tz=timezone.utc)) - protect_recent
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
    skipped_active_venvs: list[Path] | None = None,
    skipped_dirty: list[Path] | None = None,
) -> ScanSummary:
    """Build a ScanSummary from scanned results."""
    return ScanSummary(
        total_size=calculate_total_size(results),
        items=results,
        skipped_errors=skipped_errors if skipped_errors is not None else [],
        skipped_tracked=skipped_tracked if skipped_tracked is not None else [],
        skipped_active_venvs=skipped_active_venvs if skipped_active_venvs is not None else [],
        skipped_dirty=skipped_dirty if skipped_dirty is not None else [],
    )
