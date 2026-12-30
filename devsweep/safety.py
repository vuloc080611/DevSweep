"""Guards that keep DevSweep away from anything it cannot prove is a rebuildable artifact.

Three independent questions are asked about a folder before it may be listed or removed:

1. Is it inside an installed tool or application? (`locked_location`)
2. Does it hold a file that exists nowhere else in the project? (`find_only_copy`)
3. Does Git consider it part of the user's work? (`git_objection`)

Each returns a short human-readable reason, or None when there is no objection.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

from devsweep.utils import is_entry_link, to_extended_path

HOLD_DIR_NAME = ".devsweep-hold"

# Names people also use for their own folders. Everything else DevSweep knows has a tool-specific name.
GENERIC_NAMES: frozenset[str] = frozenset(
    {"build", "dist", "out", "target", "coverage", "bin", "obj", "deps", "_build", "test-results"}
)

# Consecutive path components (case-insensitive) that belong to an installed tool or application.
_LOCKED_SEQUENCES: tuple[tuple[str, ...], ...] = (
    (HOLD_DIR_NAME,),
    (".devsweep",),
    (".nvm",),
    (".fnm",),
    (".volta",),
    (".nodenv",),
    (".asdf",),
    (".mise",),
    (".bun",),
    (".deno",),
    (".npm-global",),
    (".pyenv",),
    (".rbenv",),
    (".rvm",),
    (".sdkman",),
    (".cargo",),
    (".rustup",),
    (".conda",),
    ("miniconda3",),
    ("anaconda3",),
    ("miniforge3",),
    ("mambaforge",),
    ("site-packages",),
    ("dist-packages",),
    ("pipx", "venvs"),
    ("uv", "tools"),
    (".oh-my-zsh",),
    (".vscode", "extensions"),
    (".vscode-insiders", "extensions"),
    (".vscode-oss", "extensions"),
    (".vscode-server",),
    (".cursor", "extensions"),
    (".cursor-server",),
    (".windsurf", "extensions"),
    (".antigravity", "extensions"),
    (".config",),
    (".local", "share"),
    (".local", "lib"),
    (".var", "app"),
    (".ssh",),
    (".gnupg",),
    (".aws",),
    (".docker",),
    (".ollama",),
    ("library", "application support"),
    ("library", "containers"),
    ("library", "group containers"),
    ("appdata", "roaming"),
    ("appdata", "locallow"),
    ("program files",),
    ("program files (x86)",),
    ("programdata",),
    ("resources", "app"),
    ("resources", "app.asar.unpacked"),
)

_DOCUMENTS = frozenset(
    [".doc", ".docx", ".odt", ".rtf", ".pages", ".xls", ".xlsx", ".ods", ".numbers", ".csv", ".ppt", ".pptx", ".key", ".odp", ".pdf", ".psd", ".ai", ".sketch", ".fig", ".xd", ".blend", ".indd"]
)
_DATA_AND_SECRETS = frozenset(
    [".db", ".sqlite", ".sqlite3", ".mdb", ".accdb", ".sql", ".bak", ".dump", ".pem", ".p12", ".pfx", ".jks", ".keystore", ".kdbx", ".mobileprovision"]
)
_PHOTOS_AND_FOOTAGE = frozenset(
    [".jpg", ".jpeg", ".heic", ".cr2", ".cr3", ".nef", ".arw", ".dng", ".raw", ".mov", ".mp4", ".avi", ".mkv", ".wav", ".flac", ".m4a"]
)
_SCRIPTS = frozenset({".sh", ".ps1", ".bat", ".cmd"})
_ENV_TEMPLATES = frozenset({".env.example", ".env.sample", ".env.template", ".env.test"})

# Bundlers copy and rename media into these, so photos there say nothing about ownership.
_MEDIA_OUTPUT_NAMES = frozenset({"build", "dist", "out", "test-results"})

_ENTRY_BUDGET = 20_000
_MAX_SUSPECTS = 25


def locked_location(path: Path) -> str | None:
    """Return why `path` belongs to an installed tool or application, or None."""
    parts = [part.casefold() for part in path.parts]
    for index, part in enumerate(parts):
        following = parts[index + 1] if index + 1 < len(parts) else ""
        if part.endswith(".app") and following == "contents":
            return "inside a macOS application"
        # %LOCALAPPDATA% holds installed programs; only its Temp folder is scratch space.
        if (
            part == "appdata"
            and following == "local"
            and index + 2 < len(parts)
            and parts[index + 2] != "temp"
        ):
            return "inside Windows application data"
        for sequence in _LOCKED_SEQUENCES:
            if tuple(parts[index : index + len(sequence)]) == sequence:
                return f"inside {'/'.join(path.parts[index : index + len(sequence)])}, an installed tool or its data"
    return None


def iter_files(
    root: Path,
    *,
    skip_dirs: frozenset[str] = frozenset(),
    budget: int = _ENTRY_BUDGET,
    raise_at_limit: bool = False,
) -> Iterator[os.DirEntry[str]]:
    """Yield file entries breadth-first without following links, giving up after `budget` entries.

    With `raise_at_limit` the caller hears about it, because "found nothing" would be a guess.
    """
    queue = [os.fspath(root)]
    seen = 0
    while queue:
        next_level: list[str] = []
        for directory in queue:
            try:
                with os.scandir(to_extended_path(directory)) as entries:
                    for entry in entries:
                        seen += 1
                        if seen > budget:
                            if raise_at_limit:
                                raise OverflowError(budget)
                            return
                        if is_entry_link(entry):
                            continue
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                if entry.name not in skip_dirs:
                                    next_level.append(entry.path)
                            else:
                                yield entry
                        except OSError:
                            continue
            except OSError:
                continue
        queue = next_level


def _looks_personal(name: str, folder_name: str) -> bool:
    lowered = name.casefold()
    suffix = os.path.splitext(lowered)[1]
    if suffix in _DOCUMENTS or suffix in _DATA_AND_SECRETS:
        return True
    if lowered == ".env" or (lowered.startswith(".env.") and lowered not in _ENV_TEMPLATES):
        return True
    if lowered in {"id_rsa", "id_ed25519"}:
        return True
    if suffix in {".apk", ".aab", ".ipa"} and "signed" in lowered and "unsigned" not in lowered:
        return True
    if folder_name == "bin" and suffix in _SCRIPTS:
        return True
    return suffix in _PHOTOS_AND_FOOTAGE and folder_name not in _MEDIA_OUTPUT_NAMES


def find_only_copy(folder: Path, *, artifact_names: frozenset[str] = frozenset()) -> str | None:
    """Return the name of a personal-looking file in `folder` with no twin elsewhere in the project.

    Builds copy fixtures, migrations and certificates into their output all the time, so such a file
    only matters when the project does not also hold it (same name, same size) outside of artifacts.
    """
    if folder.name not in GENERIC_NAMES:
        return None

    suspects: dict[tuple[str, int], str] = {}
    for entry in iter_files(folder):
        if not _looks_personal(entry.name, folder.name):
            continue
        try:
            size = entry.stat(follow_symlinks=False).st_size
        except OSError:
            size = -1
        suspects[(entry.name, size)] = entry.name
        if len(suspects) >= _MAX_SUSPECTS:
            break
    if not suspects:
        return None

    skip = artifact_names | GENERIC_NAMES | {".git", "node_modules"}
    for entry in iter_files(folder.parent, skip_dirs=skip):
        try:
            suspects.pop((entry.name, entry.stat(follow_symlinks=False).st_size), None)
        except OSError:
            continue
        if not suspects:
            return None
    return next(iter(suspects.values()))


def find_nested_repository(folder: Path) -> str | None:
    """Return the relative path of a Git repository inside a generically named folder, or None."""
    if folder.name not in GENERIC_NAMES or folder.name == "deps":
        return None
    level = [folder]
    for _ in range(4):
        below: list[Path] = []
        for directory in level:
            try:
                with os.scandir(to_extended_path(directory)) as entries:
                    for entry in entries:
                        if entry.name == ".git":
                            return directory.name
                        # CMake's FetchContent clones dependencies into build/_deps.
                        if entry.name == "_deps" or is_entry_link(entry):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            below.append(directory / entry.name)
            except OSError:
                continue
            if len(below) > 500:
                break
        level = below
    return None


def run_git(cwd: Path, *args: str, timeout: float = 15.0) -> subprocess.CompletedProcess[str] | None:
    """Run a read-only git query. None means git is missing, timed out or could not start."""
    if shutil.which("git") is None:
        return None
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}
    try:
        return subprocess.run(
            ["git", "-C", str(cwd), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=timeout,
            env=env,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None


def git_objection(folder: Path, git_root: Path | None) -> str | None:
    """Return why Git says a generically named folder may be the user's own work, or None."""
    if folder.name not in GENERIC_NAMES or git_root is None:
        return None
    ignored = run_git(git_root, "check-ignore", "-q", "--", str(folder))
    if ignored is None or ignored.returncode not in (0, 1):
        return "Git could not be asked whether this folder is your work"
    if ignored.returncode == 0:
        return None
    return "not in .gitignore, so it may be work you have not committed yet"


def find_content_lock(
    folder: Path, *, artifact_names: frozenset[str] = frozenset()
) -> str | None:
    """Return why the contents of a generically named folder may be somebody's work, or None."""
    only_copy = find_only_copy(folder, artifact_names=artifact_names)
    if only_copy is not None:
        return f"holds {only_copy}, which exists nowhere else in the project"
    nested = find_nested_repository(folder)
    if nested is not None:
        return f"contains a Git repository ({nested})"
    return None


def find_lock_reason(
    folder: Path,
    *,
    git_root: Path | None = None,
    artifact_names: frozenset[str] = frozenset(),
) -> str | None:
    """Return the first reason `folder` must be left alone, or None."""
    return (
        locked_location(folder)
        or find_content_lock(folder, artifact_names=artifact_names)
        or git_objection(folder, git_root)
    )
