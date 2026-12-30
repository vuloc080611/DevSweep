"""Agent worktrees and AI tool data: what may go, and the many reasons to keep something."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

import devsweep
from devsweep import ai_data, cli_ai, worktrees
from devsweep.ai_data import editor_data_dir, is_cursor_running, scan_ai_data
from devsweep.cli import app
from devsweep.hold import list_holds
from devsweep.worktrees import Worktree, agent_for, find_worktrees

runner = CliRunner()
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
ALWAYS_IDLE = timedelta(0)


def git(cwd: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false"]
    done = subprocess.run(
        ["git", *identity, *args], cwd=cwd, check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    root.mkdir()
    git(root, "init")
    (root / ".gitignore").write_text("node_modules/\ndist/\n.env\nnotes/\n", encoding="utf-8")
    (root / "package.json").write_text("{}", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "start")
    (root / ".env").write_text("KEY=1", encoding="utf-8")
    return root


def add_worktree(repo: Path, name: str = "task", *extra: str) -> Path:
    """A finished agent checkout: committed work, installed packages, the main `.env` copied in."""
    path = repo / ".claude" / "worktrees" / name
    git(repo, "worktree", "add", *(extra or ("-b", name)), str(path))
    (path / "node_modules" / "x").mkdir(parents=True)
    (path / "node_modules" / "x" / "index.js").write_text("x" * 5000, encoding="utf-8")
    shutil.copy(repo / ".env", path / ".env")
    return path


def judge(repo: Path, idle: timedelta = ALWAYS_IDLE) -> Worktree:
    (found,) = find_worktrees([repo], idle=idle)
    return found


@needs_git
def test_finished_worktree_can_go(repo: Path) -> None:
    add_worktree(repo)
    found = judge(repo)
    assert found.keep_reason is None
    assert found.agent == "Claude Code"
    assert found.branch == "task"
    assert found.size_bytes >= 5000


def _uncommitted(path: Path, repo: Path) -> None:
    (path / "package.json").write_text('{"a": 1}', encoding="utf-8")


def _untracked(path: Path, repo: Path) -> None:
    (path / "new.js").write_text("x", encoding="utf-8")


def _staged(path: Path, repo: Path) -> None:
    (path / "new.js").write_text("x", encoding="utf-8")
    git(path, "add", "new.js")


def _own_env(path: Path, repo: Path) -> None:
    (path / ".env").write_text("KEY=2", encoding="utf-8")


def _ignored_notes(path: Path, repo: Path) -> None:
    (path / "notes").mkdir()
    (path / "notes" / "idea.md").write_text("x", encoding="utf-8")


def _contract_in_dist(path: Path, repo: Path) -> None:
    (path / "dist").mkdir()
    (path / "dist" / "contract.docx").write_text("x", encoding="utf-8")


def _locked(path: Path, repo: Path) -> None:
    git(repo, "worktree", "lock", str(path))


def _hidden_change(path: Path, repo: Path) -> None:
    git(path, "update-index", "--assume-unchanged", "package.json")
    (path / "package.json").write_text('{"a": 1}', encoding="utf-8")


def _loose_commit(path: Path, repo: Path) -> None:
    git(path, "checkout", "--detach")
    git(path, "commit", "--allow-empty", "-m", "on no branch")


def _merge(path: Path, repo: Path) -> None:
    git_dir = Path(git(path, "rev-parse", "--absolute-git-dir"))
    (git_dir / "MERGE_HEAD").write_text(git(path, "rev-parse", "HEAD"), encoding="utf-8")


def _cloned_inside(path: Path, repo: Path) -> None:
    (path / "notes" / "clone").mkdir(parents=True)
    git(path / "notes" / "clone", "init")


@needs_git
@pytest.mark.parametrize(
    ("spoil", "reason"),
    [
        (_uncommitted, "uncommitted"),
        (_untracked, "uncommitted"),
        (_staged, "uncommitted"),
        (_own_env, ".env"),
        (_ignored_notes, "notes"),
        (_contract_in_dist, "dist"),
        (_locked, "locked"),
        (_hidden_change, "hidden"),
        (_loose_commit, "no branch"),
        (_merge, "merge"),
        (_cloned_inside, "notes"),
    ],
)
def test_unfinished_worktrees_are_kept(
    repo: Path, spoil: Callable[[Path, Path], None], reason: str
) -> None:
    path = add_worktree(repo)
    spoil(path, repo)
    kept = judge(repo).keep_reason
    assert kept is not None
    assert reason in kept
    result = runner.invoke(app, ["ai", "clean", str(repo), "--yes", "--idle", "0d"])
    assert result.exit_code in {0, 2}, result.output
    assert path.is_dir()


@needs_git
def test_recent_worktree_is_kept(repo: Path) -> None:
    add_worktree(repo)
    assert judge(repo, timedelta(days=1)).keep_reason == "used recently"


@needs_git
def test_detached_worktree_on_a_known_commit_can_go(repo: Path) -> None:
    add_worktree(repo, "look", "--detach")
    assert judge(repo).keep_reason is None


@needs_git
def test_silence_from_git_keeps_everything(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    add_worktree(repo)
    real = worktrees.run_git

    def flaky(cwd: Path, *args: str, timeout: float = 15.0) -> object:
        return None if args[0] == "status" else real(cwd, *args, timeout=timeout)

    monkeypatch.setattr(worktrees, "run_git", flaky)
    assert judge(repo).keep_reason == "Git did not answer"


def _age(repo: Path) -> None:
    """Pretend the worktrees were last used ten days ago."""
    then = time.time() - 10 * 86400
    for base in (repo / ".claude", repo / ".git" / "worktrees"):
        for folder, _, files in os.walk(base):
            for name in files:
                os.utime(Path(folder) / name, (then, then))


@needs_git
def test_clean_undo_and_purge(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_ai, "scan_ai_data", lambda: [])
    path = add_worktree(repo)
    _age(repo)
    result = runner.invoke(app, ["ai", "clean", str(repo), "--yes"])
    assert result.exit_code == 0, result.output
    assert not path.exists()

    assert runner.invoke(app, ["undo"]).exit_code == 0
    assert git(path, "status", "--porcelain") == ""
    assert (path / "node_modules/x/index.js").is_file()

    _age(repo)
    runner.invoke(app, ["ai", "clean", str(repo), "--yes"])
    assert runner.invoke(app, ["purge", "--yes"]).exit_code == 0
    assert "worktrees" not in git(repo, "worktree", "list")
    git(repo, "checkout", "task")  # the branch survived and is free again


@needs_git
def test_own_worktrees_need_all(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_ai, "scan_ai_data", lambda: [])
    mine = repo.parent / "shop-hotfix"
    git(repo, "worktree", "add", "-b", "hotfix", str(mine))
    then = time.time() - 10 * 86400
    for item in [*mine.iterdir(), *(repo / ".git/worktrees/shop-hotfix").iterdir()]:
        if item.is_file():
            os.utime(item, (then, then))
    os.utime(repo / ".git/worktrees/shop-hotfix/logs/HEAD", (then, then))
    runner.invoke(app, ["ai", "clean", str(repo), "--yes"])
    assert mine.is_dir()
    result = runner.invoke(app, ["ai", "clean", str(repo), "--yes", "--all"])
    assert not mine.exists(), result.output


@needs_git
def test_scan_json_and_bare_command(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    add_worktree(repo)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(cli_ai, "scan_ai_data", lambda: [])
    data = json.loads(runner.invoke(app, ["ai", "scan", str(repo), "--json"]).output)
    assert data["worktrees"][0]["agent"] == "Claude Code"
    assert data["worktrees"][0]["removable"] is False
    result = runner.invoke(app, ["ai"])
    assert result.exit_code == 0
    assert "Agent worktrees" in result.output


def test_agent_for() -> None:
    assert agent_for(Path("/home/a/.cursor/worktrees/shop/abc")) == "Cursor"
    assert agent_for(Path("/home/a/code/shop-hotfix")) is None


# ---- Data kept by AI tools ----


@pytest.fixture()
def cursor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in ("APPDATA", "XDG_CONFIG_HOME", "OLLAMA_MODELS", "HF_HOME"):
        monkeypatch.delenv(name, raising=False)
    storage = editor_data_dir("Cursor", tmp_path) / "globalStorage"
    storage.mkdir(parents=True)
    (storage / "state.vscdb.backup").write_bytes(b"b" * 900)
    old = time.time() - 1000
    os.utime(storage / "state.vscdb.backup", (old, old))
    (storage / "state.vscdb").write_bytes(b"d" * 1000)
    return storage


def _backup(home: Path, running: bool | None) -> ai_data.AiData:
    items = scan_ai_data(home, running=lambda: running)
    return next(item for item in items if item.path.name == "state.vscdb.backup")


def test_cursor_backup_can_go_only_when_cursor_is_closed(tmp_path: Path, cursor: Path) -> None:
    assert _backup(tmp_path, False).removable
    assert _backup(tmp_path, True).keep_reason == "quit Cursor first"
    assert not _backup(tmp_path, None).removable


def test_cursor_backup_stays_when_it_is_the_better_copy(tmp_path: Path, cursor: Path) -> None:
    os.utime(cursor / "state.vscdb.backup")
    os.utime(cursor / "state.vscdb", (1, 1))
    assert not _backup(tmp_path, False).removable
    (cursor / "state.vscdb").unlink()
    assert "only copy" in str(_backup(tmp_path, False).keep_reason)


def test_chats_are_never_removable(tmp_path: Path, cursor: Path) -> None:
    (tmp_path / ".claude" / "projects").mkdir(parents=True)
    (tmp_path / ".claude" / "projects" / "a.jsonl").write_text("chat", encoding="utf-8")
    items = scan_ai_data(tmp_path, running=lambda: False)
    assert {item.tool for item in items} == {"Cursor", "Claude Code"}
    assert [item.path.name for item in items if item.removable] == ["state.vscdb.backup"]


def test_backup_goes_to_the_holding_area_and_back(
    tmp_path: Path, cursor: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        cli_ai, "scan_ai_data", lambda: scan_ai_data(tmp_path, running=lambda: False)
    )
    empty = tmp_path / "empty"
    empty.mkdir()
    result = runner.invoke(app, ["ai", "clean", str(empty), "--yes"])
    assert result.exit_code == 0, result.output
    assert not (cursor / "state.vscdb.backup").exists()
    assert (cursor / "state.vscdb").read_bytes() == b"d" * 1000
    assert len(list_holds()) == 1
    runner.invoke(app, ["undo"])
    assert (cursor / "state.vscdb.backup").read_bytes() == b"b" * 900


def test_process_list_answers_or_admits_it_cannot(monkeypatch: pytest.MonkeyPatch) -> None:
    assert is_cursor_running() in {True, False, None}

    def broken(*args: object, **kwargs: object) -> None:
        raise OSError

    monkeypatch.setattr(ai_data.subprocess, "run", broken)
    assert is_cursor_running() is None


def test_skill_is_shipped_and_identical(tmp_path: Path) -> None:
    printed = runner.invoke(app, ["ai", "skill"]).output
    assert printed.startswith("---\nname: devsweep\n")
    runner.invoke(app, ["ai", "skill", "--install", str(tmp_path)])
    assert (tmp_path / "devsweep" / "SKILL.md").read_text(encoding="utf-8") == printed
    root = Path(devsweep.__file__).parent.parent
    published = root / "skills" / "devsweep" / "SKILL.md"
    if published.is_file():
        assert published.read_text(encoding="utf-8") == printed
