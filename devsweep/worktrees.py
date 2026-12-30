"""Find Git worktrees that AI agents left behind, and prove which ones can go.

An agent that works in parallel gets its own checkout, with its own `node_modules`. When the task is
done the checkout usually stays. Removing one loses nothing when all of it is committed on a branch,
because the branch stays. Everything else keeps the worktree: any doubt, and any silence from Git.
"""

from __future__ import annotations

import filecmp
import os
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from devsweep.activity import detect_directory_in_use
from devsweep.safety import find_content_lock, iter_files, run_git
from devsweep.scanner import ARTIFACT_NAMES, is_cleanable_folder, measure_dir
from devsweep.utils import is_entry_link, is_path_junction, resolve_user_path

WORKTREE_KIND = "worktree"
DEFAULT_IDLE = timedelta(days=1)
_MAX_DEPTH = 6
_SKIPPED_FOLDERS = ARTIFACT_NAMES | {
    "Library", "AppData", "Applications", ".cache", ".npm", ".cargo", ".rustup", ".nvm", ".local",
    ".vscode", ".gradle", ".m2", ".Trash", "$Recycle.Bin", ".devsweep-hold",
}

# Path fragments that agent tools use for their own checkouts.
_AGENT_HOMES: tuple[tuple[tuple[str, ...], str], ...] = (
    ((".claude", "worktrees"), "Claude Code"),
    ((".cursor", "worktrees"), "Cursor"),
    ((".codex", "worktrees"), "Codex"),
    ((".gemini", "worktrees"), "Gemini CLI"),
    ((".antigravity", "worktrees"), "Antigravity"),
    ((".windsurf", "worktrees"), "Windsurf"),
    ((".copilot", "worktrees"), "Copilot"),
    ((".opencode", "worktrees"), "OpenCode"),
    (("conductor", "workspaces"), "Conductor"),
)

# Folders with more entries than this are kept rather than compared.
_MAX_COMPARED = 5_000

_IN_PROGRESS: tuple[tuple[str, str], ...] = (
    ("MERGE_HEAD", "merge"),
    ("rebase-merge", "rebase"),
    ("rebase-apply", "rebase"),
    ("CHERRY_PICK_HEAD", "cherry-pick"),
    ("REVERT_HEAD", "revert"),
    ("BISECT_LOG", "bisect"),
)

# Ignored files that tools write by themselves and nobody misses.
_JUNK_NAMES = frozenset({".ds_store", "thumbs.db", "desktop.ini", "next-env.d.ts", ".eslintcache"})
_JUNK_SUFFIXES = (".pyc", ".pyo", ".tsbuildinfo")


@dataclass(slots=True)
class Worktree:
    """A linked worktree. `keep_reason` is None only when every check passed."""

    path: Path
    main: Path
    branch: str | None
    agent: str | None
    size_bytes: int = 0
    last_activity: datetime | None = None
    keep_reason: str | None = None


@dataclass(slots=True)
class _Listed:
    path: Path
    branch: str | None = None
    locked: bool = False
    bare: bool = False
    missing: bool = False


def agent_for(path: Path) -> str | None:
    """Name the tool whose folder layout this path follows, or None for a hand-made worktree."""
    parts = tuple(part.casefold() for part in path.parts)
    for fragment, name in _AGENT_HOMES:
        for index in range(len(parts) - len(fragment)):
            if parts[index : index + len(fragment)] == fragment:
                return name
    return None


def default_roots(home: Path | None = None) -> list[Path]:
    """The current folder plus the places where agent tools keep their checkouts."""
    base = home or Path.home()
    homes = [base.joinpath(*fragment) for fragment, _ in _AGENT_HOMES]
    return [Path.cwd(), *(path for path in homes if path.is_dir())]


def _find_checkouts(root: Path) -> list[Path]:
    """Return folders under `root` (or above it) that contain a `.git` file or folder."""
    found: list[Path] = []
    for parent in (root, *root.parents):
        if (parent / ".git").exists():
            found.append(parent)
            break
    level = [root]
    for _ in range(_MAX_DEPTH):
        below: list[Path] = []
        for directory in level:
            try:
                with os.scandir(directory) as entries:
                    children = list(entries)
            except OSError:
                continue
            if any(entry.name == ".git" for entry in children):
                # Git itself knows about every worktree of this repository.
                found.append(directory)
                continue
            for entry in children:
                if entry.name in _SKIPPED_FOLDERS or is_entry_link(entry):
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        below.append(directory / entry.name)
                except OSError:
                    continue
        level = below
    return found


def _list_worktrees(checkout: Path) -> list[_Listed]:
    """Parse `git worktree list`. The first entry is the main worktree."""
    answer = run_git(checkout, "worktree", "list", "--porcelain")
    if answer is None or answer.returncode != 0:
        return []
    listed: list[_Listed] = []
    for line in answer.stdout.splitlines():
        key, _, value = line.partition(" ")
        if key == "worktree":
            listed.append(_Listed(Path(value)))
        elif listed and key == "branch":
            listed[-1].branch = value.removeprefix("refs/heads/")
        elif listed and key == "locked":
            listed[-1].locked = True
        elif listed and key == "bare":
            listed[-1].bare = True
        elif listed and key == "prunable":
            listed[-1].missing = True
    return listed


def _git_dir(worktree: Path) -> Path | None:
    answer = run_git(worktree, "rev-parse", "--absolute-git-dir")
    if answer is None or answer.returncode != 0 or not answer.stdout.strip():
        return None
    return Path(answer.stdout.strip())


def _is_same_file(left: Path, right: Path) -> bool:
    try:
        return right.is_file() and filecmp.cmp(left, right, shallow=False)
    except OSError:
        return False


def _only_copy_among_ignored(worktree: Path, main: Path) -> str | None:
    """Return an ignored file or folder that is neither an artifact nor a copy of one in `main`.

    Agents get `.env` files copied into their checkout. An identical copy is safe to lose, an edited
    one is not. Git itself never warns about ignored files.
    """
    answer = run_git(
        worktree, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory"
    )
    if answer is None or answer.returncode != 0:
        return "ignored files (Git did not answer)"
    for relative in filter(None, answer.stdout.split("\0")):
        path = worktree / relative
        if path.is_symlink() or is_path_junction(path) or _is_junk(path.name):
            continue  # Removing a link leaves the thing it points to.
        if path.is_dir():
            if not _is_rebuildable(path) and not _is_copy_of(path, main / relative):
                return relative
        elif not _is_same_file(path, main / relative):
            return relative
    return None


def _is_copy_of(folder: Path, original: Path) -> bool:
    """Return True if every file in `folder` also exists, byte for byte, in `original`."""
    try:
        return all(
            _is_junk(entry.name)
            or _is_same_file(Path(entry.path), original / os.path.relpath(entry.path, folder))
            for entry in iter_files(folder, budget=_MAX_COMPARED, raise_at_limit=True)
        )
    except (OverflowError, ValueError):
        return False


def _is_junk(name: str) -> bool:
    lowered = name.casefold()
    return lowered in _JUNK_NAMES or lowered.endswith(_JUNK_SUFFIXES)


def _is_rebuildable(folder: Path) -> bool:
    """The usual checks, minus location: agent folders are where these worktrees live."""
    if not is_cleanable_folder(folder):
        return False
    return find_content_lock(folder, artifact_names=ARTIFACT_NAMES) is None


def _latest_activity(worktree: Path, git_dir: Path) -> datetime:
    latest = 0.0
    hints = [git_dir / "HEAD", git_dir / "index", git_dir / "logs" / "HEAD"]
    for hint in hints:
        try:
            latest = max(latest, hint.stat().st_mtime)
        except OSError:
            continue
    for entry in iter_files(worktree, skip_dirs=ARTIFACT_NAMES | {".git"}, budget=200_000):
        try:
            latest = max(latest, entry.stat(follow_symlinks=False).st_mtime)
        except OSError:
            continue
    return datetime.fromtimestamp(latest, tz=timezone.utc)


def _why_keep(found: Worktree, listed: _Listed, idle: timedelta) -> str | None:
    """Run every check, cheapest first. None means nothing would be lost."""
    path = found.path
    if listed.locked:
        return "locked with `git worktree lock`"
    git_dir = _git_dir(path)
    if git_dir is None:
        return "Git did not answer"
    for marker, operation in _IN_PROGRESS:
        if (git_dir / marker).exists():
            return f"a {operation} is in progress"

    status = run_git(path, "status", "--porcelain", "--untracked-files=all", timeout=60)
    if status is None or status.returncode != 0:
        return "Git did not answer"
    changes = len(status.stdout.splitlines())
    if changes:
        return f"{changes} uncommitted change(s)"

    hidden = run_git(path, "ls-files", "-v")
    if hidden is None or hidden.returncode != 0:
        return "Git did not answer"
    for line in hidden.stdout.splitlines():
        # Lower case means assume-unchanged, S means skip-worktree: `git status` hides both.
        if (line[:1].islower() or line[:1] == "S") and (path / line[2:]).exists():
            return f"{line[2:]} is hidden from `git status`"

    if listed.branch is None:
        holders = run_git(path, "for-each-ref", "--contains", "HEAD", "--count=1")
        if holders is None or holders.returncode != 0:
            return "Git did not answer"
        if not holders.stdout.strip():
            return "commits that are on no branch"

    only_copy = _only_copy_among_ignored(path, found.main)
    if only_copy is not None:
        return f"{only_copy} exists only here"

    found.last_activity = _latest_activity(path, git_dir)
    if datetime.now(tz=timezone.utc) - found.last_activity < idle:
        return "used recently"
    if Path.cwd().is_relative_to(path.resolve()):
        return "you are inside it"
    in_use, reason = detect_directory_in_use(path)
    return reason if in_use else None


def find_worktrees(roots: Sequence[Path], *, idle: timedelta = DEFAULT_IDLE) -> list[Worktree]:
    """List every linked worktree of the repositories under `roots`, judged and measured."""
    worktrees: dict[str, Worktree] = {}
    repositories: set[str] = set()
    for root in roots:
        for checkout in _find_checkouts(resolve_user_path(root)):
            if os.path.normcase(str(checkout)) in worktrees:
                continue
            listed = _list_worktrees(checkout)
            if not listed or os.path.normcase(str(listed[0].path)) in repositories:
                continue
            main = listed[0].path
            repositories.add(os.path.normcase(str(main)))
            for item in listed[1:]:
                if item.missing or item.bare or not item.path.is_dir():
                    continue
                found = Worktree(item.path, main, item.branch, agent_for(item.path))
                found.keep_reason = _why_keep(found, item, idle)
                size = measure_dir(item.path)
                found.size_bytes = size.reclaimable if size is not None else 0
                worktrees[os.path.normcase(str(item.path))] = found
    return sorted(worktrees.values(), key=lambda item: item.size_bytes, reverse=True)


def recheck(worktree: Worktree, *, idle: timedelta = DEFAULT_IDLE) -> str | None:
    """Judge one worktree again, right before moving it."""
    for item in _list_worktrees(worktree.main):
        if item.path == worktree.path:
            return _why_keep(worktree, item, idle)
    return "Git no longer lists it"


def forget(repository: Path, original: Path) -> None:
    """Drop Git's record of a worktree that is gone for good, so its branch can be used elsewhere."""
    if not original.exists():
        run_git(repository, "worktree", "remove", str(original))
