"""Unit tests for safe folder deletion and protected path enforcement."""

import shutil
from pathlib import Path
from typing import Any

import pytest

from devsweep.cleaner import delete_folders, is_protected_path, validate_deletion_target
from devsweep.models import DeleteResult


@pytest.mark.parametrize(
    "protected",
    [
        Path("/"),
        Path("/home"),
        Path("/usr"),
        Path("/usr/local/node_modules"),
        Path("/etc"),
        Path("C:\\"),
        Path("C:\\Windows"),
        Path("c:\\windows\\system32\\node_modules"),
        Path("C:\\Users"),
        Path("C:\\Program Files"),
    ],
)
def test_is_protected_path_blocks_system_paths(protected: Path) -> None:
    """Verify critical POSIX and Windows paths are always protected."""
    assert is_protected_path(protected) is True


def test_is_protected_path_protects_home_and_allows_temp_project(tmp_path: Path) -> None:
    """Verify user home is protected while temp cleanable folders inside it are allowed."""
    assert is_protected_path(Path.home()) is True
    assert is_protected_path(Path.home().parent) is True

    nm = tmp_path / "project" / "node_modules"
    nm.mkdir(parents=True)
    assert is_protected_path(nm) is False


@pytest.mark.bare_names
def test_delete_folders_removes_only_selected_cleanable_dirs(tmp_path: Path) -> None:
    """Verify delete_folders removes targeted cleanable dirs and reports freed bytes."""
    src = tmp_path / "project" / "src"
    nm = tmp_path / "project" / "node_modules"
    venv = tmp_path / "project" / ".venv"
    src.mkdir(parents=True)
    (nm / "pkg").mkdir(parents=True)
    venv.mkdir(parents=True)

    (src / "main.py").write_bytes(b"s" * 500)
    (nm / "pkg" / "index.js").write_bytes(b"n" * 1200)
    (venv / "pyvenv.cfg").write_bytes(b"v" * 300)

    progress_events: list[tuple[Path, int, int]] = []
    result = delete_folders(
        [nm, venv],
        allowed_roots=[tmp_path],
        on_progress=lambda p, i, t: progress_events.append((p, i, t)),
    )

    assert isinstance(result, DeleteResult)
    assert not nm.exists()
    assert not venv.exists()
    assert src.exists()
    assert result.deleted == [nm, venv]
    assert result.deleted_count == 2
    assert result.failed_count == 0
    assert result.skipped_count == 0
    assert result.freed_bytes == 1500
    assert progress_events == [(nm, 1, 2), (venv, 2, 2)]


def test_delete_folders_blocks_outside_allowed_scope(tmp_path: Path) -> None:
    """Verify paths outside allowed_roots are skipped and never deleted."""
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside" / "node_modules"
    workspace.mkdir()
    outside.mkdir(parents=True)
    (outside / "file.js").write_bytes(b"x" * 100)

    result = delete_folders([outside], allowed_roots=[workspace])

    assert outside.exists()
    assert result.deleted_count == 0
    assert result.skipped_count == 1
    assert "outside allowed cleanup scope" in result.skipped[0][1].lower()
    assert result.freed_bytes == 0


def test_delete_folders_blocks_root_non_cleanable_and_protected(tmp_path: Path) -> None:
    """Verify root folder itself, non-cleanable dirs, and protected paths are skipped."""
    src = tmp_path / "src"
    src.mkdir()

    result = delete_folders(
        [tmp_path, src, Path("/"), Path("/usr"), Path("C:\\Windows")],
        allowed_roots=[tmp_path],
    )

    assert tmp_path.exists()
    assert src.exists()
    assert result.deleted_count == 0
    assert result.skipped_count == 5


def test_validate_deletion_target_blocks_symlinks_and_junctions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify symlinks and Windows junctions are rejected before resolution."""
    nm = tmp_path / "node_modules"
    nm.mkdir()

    monkeypatch.setattr(Path, "is_symlink", lambda self: self == nm)
    ok, reason = validate_deletion_target(nm, allowed_roots=[tmp_path])
    assert ok is False
    assert reason is not None
    assert "symlink" in reason.lower()


def test_delete_folders_dry_run_preserves_directories(tmp_path: Path) -> None:
    """Verify dry_run=True skips deletion while keeping directories intact."""
    nm = tmp_path / "app" / "node_modules"
    nm.mkdir(parents=True)
    (nm / "a.js").write_bytes(b"a" * 256)

    result = delete_folders([nm], allowed_roots=[tmp_path], dry_run=True)

    assert nm.exists()
    assert result.deleted_count == 0
    assert result.skipped_count == 1
    assert result.freed_bytes == 0


@pytest.mark.bare_names
def test_delete_folders_handles_permission_and_os_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify PermissionError/OSError on one target is recorded without aborting others."""
    nm_locked = tmp_path / "locked" / "node_modules"
    venv_ok = tmp_path / "ok" / ".venv"
    nm_locked.mkdir(parents=True)
    venv_ok.mkdir(parents=True)
    (nm_locked / "locked.js").write_bytes(b"l" * 400)
    (venv_ok / "ok.cfg").write_bytes(b"o" * 300)

    real_rmtree = shutil.rmtree

    def fake_rmtree(path: Path | str, *args: Any, **kwargs: Any) -> None:
        if Path(path) == nm_locked.resolve():
            raise PermissionError("File is locked by another process")
        return real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", fake_rmtree)

    result = delete_folders([nm_locked, venv_ok], allowed_roots=[tmp_path], use_trash=False)

    assert nm_locked.exists()
    assert not venv_ok.exists()
    assert result.deleted == [venv_ok]
    assert result.freed_bytes == 300
    assert result.has_errors is True
    assert result.failed_count == 1
    assert result.failed[0][0] == nm_locked
    assert "locked" in result.failed[0][1].lower()


def test_delete_folders_missing_path_skipped(tmp_path: Path) -> None:
    """Verify missing target directories are skipped safely."""
    missing = tmp_path / "missing" / "node_modules"
    result = delete_folders([missing], allowed_roots=[tmp_path])

    assert result.deleted_count == 0
    assert result.skipped_count == 1
    assert "does not exist" in result.skipped[0][1].lower()
