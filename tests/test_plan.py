"""plan → review → apply → undo → purge, and what happens when the plan cannot be trusted."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from devsweep.cli import app
from devsweep.hold import list_holds

runner = CliRunner()


@pytest.fixture()
def work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "work"
    for name in ("web", "shop"):
        modules = root / name / "node_modules" / "x"
        modules.mkdir(parents=True)
        (root / name / "package.json").write_text("{}", encoding="utf-8")
        (modules / "index.js").write_text(name, encoding="utf-8")
    monkeypatch.chdir(root)
    return root


def _run(*args: str, code: int = 0) -> str:
    result = runner.invoke(app, list(args))
    assert result.exit_code == code, result.output
    return " ".join(result.output.split())


def _edit(path: Path, change: Any) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_whole_loop(work: Path) -> None:
    assert "Nothing has been removed" in _run("plan", ".")
    assert (work / "web/node_modules").is_dir()

    _run("apply", "--yes")
    assert not (work / "web/node_modules").exists()
    assert not (work / "shop/node_modules").exists()

    assert "Put back 2" in _run("undo")
    assert (work / "web/node_modules/x/index.js").read_text(encoding="utf-8") == "web"

    _run("apply", "--yes", "--skip", "1")
    assert "Deleted 1" in _run("purge", "--yes")
    assert list_holds() == []
    assert len([n for n in ("web", "shop") if (work / n / "node_modules").exists()]) == 1


def test_undo_accepts_the_id_shown_by_history(work: Path) -> None:
    _run("clean", ".", "--yes")
    entry = json.loads(runner.invoke(app, ["history", "--json"]).output)["entries"][0]
    assert entry["restorable"] is True
    assert entry["freed_bytes"] == 0, "moving a folder aside frees nothing"
    _run("undo", entry["cleanup_id"])
    assert (work / "web/node_modules").is_dir()
    entry = json.loads(runner.invoke(app, ["history", "--json"]).output)["entries"][0]
    assert entry["restorable"] is False


def test_apply_and_purge_need_a_yes(work: Path) -> None:
    _run("plan", ".")
    assert "Cancelled" in _run("apply")
    assert (work / "web/node_modules").is_dir()
    _run("apply", "--yes")
    assert "Cancelled" in _run("purge")
    assert len(list_holds()) == 1


def test_apply_dry_run_moves_nothing(work: Path) -> None:
    _run("plan", ".")
    _run("apply", "--dry-run")
    assert (work / "web/node_modules").is_dir()


def test_an_added_entry_is_not_permission(work: Path) -> None:
    """Someone, or some agent, edits the plan to add folders `plan` would never list."""
    (work / "thesis").mkdir()
    (work / "thesis/final.docx").write_text("x", encoding="utf-8")
    (work / "photos/build").mkdir(parents=True)
    (work / "photos/build/me.jpg").write_text("x", encoding="utf-8")
    outside = work.parent / "outside" / "node_modules"
    outside.mkdir(parents=True)
    (outside.parent / "package.json").write_text("{}", encoding="utf-8")
    _run("plan", ".")

    def add(data: Any) -> None:
        for path in (work / "thesis", work / "photos/build", outside, work, work / ".." / "outside"):
            data["items"].append({**data["items"][0], "path": str(path), "risk": "safe"})

    _edit(work / "devsweep-plan.json", add)
    _run("apply", "--yes")
    assert (work / "thesis/final.docx").is_file()
    assert (work / "photos/build/me.jpg").is_file()
    assert outside.is_dir()
    assert not (work / "web/node_modules").exists()


def test_a_folder_changed_after_the_plan_is_kept(work: Path) -> None:
    _run("plan", ".")
    later = time.time() + 60
    os.utime(work / "web/node_modules", (later, later))
    _run("apply", "--yes")
    assert (work / "web/node_modules").is_dir()
    assert not (work / "shop/node_modules").exists()


@pytest.mark.parametrize(
    ("age", "message"),
    [(timedelta(days=8), "8 days old"), (timedelta(days=-1), "in the future")],
)
def test_old_and_future_plans_are_refused(work: Path, age: timedelta, message: str) -> None:
    _run("plan", ".")
    created = (datetime.now(tz=timezone.utc) - age).isoformat()
    _edit(work / "devsweep-plan.json", lambda data: data.update(created_at=created))
    assert message in _run("apply", "--yes", code=2)
    assert (work / "web/node_modules").is_dir()


@pytest.mark.parametrize(
    "content",
    ["", "{", "[]", "{}", '{"version": 99}', '{"version": 1, "created_at": "x", "roots": []}'],
)
def test_broken_plans_are_refused(work: Path, content: str) -> None:
    (work / "devsweep-plan.json").write_text(content, encoding="utf-8")
    _run("apply", "--yes", code=2)
    assert (work / "web/node_modules").is_dir()


def test_missing_plan_and_unknown_entry(work: Path) -> None:
    assert "devsweep plan" in _run("apply", "--yes", code=2)
    _run("plan", ".")
    assert "no entry 9" in _run("apply", "--yes", "--skip", "9", code=2)


def test_plan_never_replaces_another_file(work: Path) -> None:
    _run("plan", ".", "-o", "web/package.json", code=2)
    assert (work / "web/package.json").read_text(encoding="utf-8") == "{}"
    _run("plan", ".")
    _run("plan", ".")  # a previous plan is fine


def test_plan_json_goes_to_stdout_only(work: Path) -> None:
    data = json.loads(runner.invoke(app, ["plan", ".", "--json"]).output)
    assert len(data["items"]) == 2
    assert data["items"][0]["rebuild"] == "npm install"
    assert not (work / "devsweep-plan.json").exists()


def test_undo_reports_what_is_in_the_way(work: Path) -> None:
    _run("clean", ".", "--yes")
    (work / "web/node_modules").mkdir()
    output = _run("undo", code=5)
    assert "already there" in output
    assert (work / "shop/node_modules").is_dir()
    assert len(list_holds()) == 1


def test_purge_older_than_keeps_recent_cleanups(work: Path) -> None:
    _run("clean", ".", "--yes")
    assert "Nothing in the holding area" in _run("purge", "--yes", "--older-than", "7d")
    assert len(list_holds()) == 1


@pytest.mark.parametrize(
    "command", [["clean", "."], ["apply"], ["purge"], ["tui", "."], ["global", "clean"]]
)
def test_agents_may_look_but_not_remove(
    work: Path, monkeypatch: pytest.MonkeyPatch, command: list[str]
) -> None:
    monkeypatch.setenv("CLAUDECODE", "1")
    _run("plan", ".")
    assert "AI agent" in _run(*command, code=2)
    assert (work / "web/node_modules").is_dir()


def test_agent_guard_can_be_lifted_on_purpose(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("DEVSWEEP_ALLOW_AGENT", "1")
    _run("clean", ".", "--yes")
    assert not (work / "web/node_modules").exists()


def test_rules_explain_agrees_with_scan(work: Path) -> None:
    (work / "photos/build").mkdir(parents=True)
    assert "Can be cleaned" in _run("rules", "--explain", str(work / "web/node_modules"))
    assert "Not cleaned" in _run("rules", "--explain", str(work / "photos/build"))
    assert "package.json" in _run("rules", "--explain", str(work / "photos/build"))


def test_vietnamese_folder_names_survive_an_old_code_page(work: Path) -> None:
    """Windows pipes in cp1252, which cannot spell these folders."""
    folder = work / "đồ án" / "node_modules"
    folder.mkdir(parents=True)
    (folder.parent / "package.json").write_text("{}", encoding="utf-8")
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
    done = subprocess.run(
        [sys.executable, "-m", "devsweep", "plan", ".", "--json"],
        cwd=work, env=env, capture_output=True, check=True,
    )
    paths = [item["path"] for item in json.loads(done.stdout.decode("utf-8"))["items"]]
    assert any("đồ án" in path for path in paths)
    subprocess.run(
        [sys.executable, "-m", "devsweep", "plan", "."],
        cwd=work, env={**env, "DEVSWEEP_LANG": "vi"}, capture_output=True, check=True,
    )


def test_held_folders_are_not_scanned(work: Path) -> None:
    held = work / ".devsweep-hold" / "x" / "0001" / "web"
    (held / "node_modules").mkdir(parents=True)
    (held / "package.json").write_text("{}", encoding="utf-8")
    data = json.loads(runner.invoke(app, ["scan", ".", "--json"]).output)
    assert data["count"] == 2
    assert data["locked"] == []
