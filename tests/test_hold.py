"""The holding area: move aside, put back, delete for good, and survive interruptions."""

from __future__ import annotations

import json
import os
import shutil
from datetime import timedelta
from pathlib import Path

import pytest

from devsweep import hold as hold_module
from devsweep.cleaner import delete_folders
from devsweep.hold import (
    find_hold,
    get_state_dir,
    hold_item,
    holds_older_than,
    list_holds,
    new_hold,
    purge_holds,
    restore_hold,
)
from devsweep.models import CleanMode


def _project(root: Path, name: str = "app") -> Path:
    modules = root / name / "node_modules"
    (modules / "x").mkdir(parents=True)
    (root / name / "package.json").write_text("{}", encoding="utf-8")
    (modules / "x" / "index.js").write_text("module.exports = 1", encoding="utf-8")
    return modules


def _hold_one(path: Path) -> hold_module.Hold:
    hold = new_hold("test")
    hold_item(hold, path, size_bytes=18, kind="node_modules")
    return hold


def test_hold_and_restore_keeps_every_byte(tmp_path: Path) -> None:
    modules = _project(tmp_path)
    hold = _hold_one(modules)
    assert not modules.exists()
    assert [h.hold_id for h in list_holds()] == [hold.hold_id]

    result = restore_hold(hold)
    assert (modules / "x" / "index.js").read_text(encoding="utf-8") == "module.exports = 1"
    assert len(result.restored) == 1
    assert list_holds() == []
    assert list((get_state_dir() / "hold").iterdir()) == []


def test_restore_never_overwrites_what_was_rebuilt(tmp_path: Path) -> None:
    modules = _project(tmp_path)
    hold = _hold_one(modules)
    modules.mkdir()
    (modules / "new.js").write_text("new", encoding="utf-8")

    result = restore_hold(hold)
    assert result.restored == []
    assert "already there" in result.conflicts[0][1]
    assert (modules / "new.js").is_file()
    assert hold.present, "the held copy must survive a refused restore"


def test_restore_recreates_a_missing_parent(tmp_path: Path) -> None:
    modules = _project(tmp_path)
    hold = _hold_one(modules)
    (modules.parent / "package.json").unlink()
    modules.parent.rmdir()
    assert len(restore_hold(hold).restored) == 1
    assert (modules / "x" / "index.js").is_file()


def test_purge_deletes_and_measures(tmp_path: Path) -> None:
    modules = _project(tmp_path)
    hold = _hold_one(modules)
    result = purge_holds([hold])
    assert len(result.purged) == 1
    assert result.disk_freed_bytes >= 0
    assert not modules.exists()
    assert list_holds() == []


def test_purge_ignores_a_manifest_that_points_elsewhere(tmp_path: Path) -> None:
    """A manifest is an ordinary text file, so it must not be able to delete arbitrary folders."""
    precious = tmp_path / "precious"
    precious.mkdir()
    (precious / "thesis.txt").write_text("x", encoding="utf-8")
    hold = _hold_one(_project(tmp_path))
    manifest = get_state_dir() / "holds" / f"{hold.hold_id}.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["items"][0]["stored"] = str(precious)
    manifest.write_text(json.dumps(data), encoding="utf-8")

    result = purge_holds(list_holds())
    assert result.purged == []
    assert len(result.failed) == 1
    assert (precious / "thesis.txt").is_file()


def test_interrupted_move_can_still_be_undone(tmp_path: Path) -> None:
    """The process died right after the rename: the manifest still says "moving"."""
    modules = _project(tmp_path)
    hold = _hold_one(modules)
    manifest = get_state_dir() / "holds" / f"{hold.hold_id}.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["items"][0]["state"] = "moving"
    manifest.write_text(json.dumps(data), encoding="utf-8")

    found = find_hold(None)
    assert found is not None
    assert len(restore_hold(found).restored) == 1
    assert modules.is_dir()


def test_failed_move_leaves_the_folder_and_no_trace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modules = _project(tmp_path)

    def busy(source: str, target: str) -> None:
        raise PermissionError("in use")

    monkeypatch.setattr(hold_module.os, "rename", busy)
    result = delete_folders([modules], allowed_roots=[tmp_path], mode=CleanMode.HOLD)
    assert result.failed_count == 1
    assert (modules / "x" / "index.js").is_file()
    assert list_holds() == []


def test_corrupt_manifest_is_skipped(tmp_path: Path) -> None:
    hold = _hold_one(_project(tmp_path))
    (get_state_dir() / "holds" / "20200101-000000-dead.json").write_text("{", encoding="utf-8")
    assert [h.hold_id for h in list_holds()] == [hold.hold_id]


def test_find_hold_by_unique_prefix(tmp_path: Path) -> None:
    hold = _hold_one(_project(tmp_path))
    assert find_hold(hold.hold_id[:10]) is not None
    assert find_hold("nope") is None


def test_holds_older_than(tmp_path: Path) -> None:
    hold = _hold_one(_project(tmp_path))
    assert holds_older_than([hold], timedelta(days=1)) == []
    assert holds_older_than([hold], timedelta(0)) == [hold]


def test_another_drive_gets_its_own_holding_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When DevSweep's home is on another volume, hold next to the project instead of copying."""
    modules = _project(tmp_path / "drive")
    home = os.fspath(get_state_dir())

    def same_device(path: Path, device: int) -> bool:
        inside = path == tmp_path / "drive" or tmp_path / "drive" in path.parents
        return inside and not os.fspath(path).startswith(home)

    monkeypatch.setattr(hold_module, "_same_device", same_device)
    hold = _hold_one(modules)
    assert (tmp_path / "drive" / ".devsweep-hold" / hold.hold_id).is_dir()
    assert len(restore_hold(hold).restored) == 1
    assert (modules / "x" / "index.js").is_file()


@pytest.mark.skipif(shutil.which("true") is None, reason="needs symlinks")
def test_purge_refuses_a_link_in_place_of_the_held_folder(tmp_path: Path) -> None:
    hold = _hold_one(_project(tmp_path))
    stored = Path(hold.items[0].stored)
    shutil.rmtree(stored)
    precious = tmp_path / "precious"
    precious.mkdir()
    (precious / "a.txt").write_text("x", encoding="utf-8")
    try:
        stored.symlink_to(precious, target_is_directory=True)
    except OSError:
        pytest.skip("links are not allowed here")
    assert purge_holds([hold]).purged == []
    assert (precious / "a.txt").is_file()


@pytest.mark.skipif(os.name == "nt", reason="POSIX owners")
def test_a_planted_holding_folder_is_not_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modules = _project(tmp_path / "drive" / "me")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (tmp_path / "drive" / ".devsweep-hold").symlink_to(elsewhere, target_is_directory=True)

    def same_device(path: Path, device: int) -> bool:
        return path == tmp_path / "drive" or tmp_path / "drive" in path.parents

    monkeypatch.setattr(hold_module, "_same_device", same_device)
    hold = _hold_one(modules)
    assert list(elsewhere.iterdir()) == []
    own = tmp_path / "drive" / "me" / ".devsweep-hold"
    assert (own / hold.hold_id).is_dir()
    assert own.stat().st_mode & 0o077 == 0
