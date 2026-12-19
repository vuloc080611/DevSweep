"""Atomic audit snapshot storage and historical disk-usage comparison for DevSweep."""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
import threading
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from devsweep.models import CacheCategory, DockerResource, FolderType, GlobalCacheItem, ScanResult
from devsweep.utils import format_size

_AUDIT_THREAD_LOCK = threading.Lock()
_MAX_AUDIT_SNAPSHOTS = 50


@dataclass(frozen=True)
class AuditSnapshot:
    """Point-in-time summary of a DevSweep disk audit run."""

    timestamp: str
    roots: list[str]
    total_reclaimable_bytes: int
    disk_free_bytes: int | None
    disk_total_bytes: int | None
    categories: dict[str, int] = field(default_factory=dict)
    stacks: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class AuditCategoryDiff:
    """Byte-level difference for one category between two audit snapshots."""

    category: str
    previous_bytes: int
    current_bytes: int
    delta_bytes: int

    @property
    def status(self) -> str:
        if self.delta_bytes > 0:
            return "increased"
        if self.delta_bytes < 0:
            return "decreased"
        return "unchanged"


@dataclass(frozen=True)
class AuditComparison:
    """Comparison between a previous audit snapshot and the current audit."""

    previous_timestamp: str
    current_timestamp: str
    total_previous_bytes: int
    total_current_bytes: int
    total_delta_bytes: int
    categories: list[AuditCategoryDiff] = field(default_factory=list)
    stacks: list[AuditCategoryDiff] = field(default_factory=list)
    fastest_growing: str | None = None


def get_audit_history_path() -> Path:
    """Return path to DevSweep's audit snapshot history file (respects DEVSWEEP_HOME)."""
    override = os.environ.get("DEVSWEEP_HOME")
    base = Path(override).expanduser() if override else (Path.home() / ".devsweep")
    return base / "audit_history.json"


@contextlib.contextmanager
def _audit_file_lock(path: Path, timeout: float = 10.0) -> Iterator[None]:
    """Acquire an in-process thread lock and cross-process OS lock next to audit_history.json."""
    lock_path = path.parent / ".audit_history.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with _AUDIT_THREAD_LOCK:
        deadline = time.monotonic() + timeout
        with open(lock_path, "a+b") as fh:
            locked = False
            try:
                while True:
                    try:
                        if sys.platform == "win32":
                            import msvcrt

                            fh.seek(0)
                            if fh.tell() == 0 and os.path.getsize(lock_path) == 0:
                                fh.write(b"0")
                                fh.flush()
                                fh.seek(0)
                            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                        else:
                            import fcntl

                            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        locked = True
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise
                        time.sleep(0.02)
                yield
            finally:
                if locked:
                    try:
                        if sys.platform == "win32":
                            import msvcrt

                            fh.seek(0)
                            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                        else:
                            import fcntl

                            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                    except OSError:
                        pass


def _atomic_write_text(path: Path, content: str) -> None:
    """Write text atomically via sibling temp file + fsync + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".audit_history.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise


def _stack_label_for_folder(folder_type: FolderType | str) -> str:
    """Group project FolderType values into user-friendly ecosystem labels."""
    if folder_type in {
        FolderType.NODE_MODULES,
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
        FolderType.TURBO,
        FolderType.PARCEL_CACHE,
    }:
        return "Node.js / Frontend"
    if folder_type in {
        FolderType.VENV,
        FolderType.PYCACHE,
        FolderType.PYTEST_CACHE,
        FolderType.MYPY_CACHE,
        FolderType.RUFF_CACHE,
        FolderType.TOX,
        FolderType.NOX,
        FolderType.HYPOTHESIS,
    }:
        return "Python"
    if folder_type == FolderType.RUST_TARGET:
        return "Rust / JVM Target"
    if folder_type == FolderType.GRADLE:
        return "Java / Gradle"
    return "Other Projects"


def build_audit_snapshot(
    *,
    roots: Sequence[Path],
    project_items: Sequence[ScanResult],
    global_items: Sequence[GlobalCacheItem],
    docker_items: Sequence[DockerResource],
    disk_free_bytes: int | None = None,
    disk_total_bytes: int | None = None,
    timestamp: str | None = None,
) -> AuditSnapshot:
    """Create a structured AuditSnapshot from current scan results."""
    proj_bytes = sum(i.size_bytes for i in project_items)
    ai_bytes = sum(i.size_bytes for i in global_items if i.category == CacheCategory.AI_ML)
    pkg_bytes = sum(i.size_bytes for i in global_items if i.category != CacheCategory.AI_ML)
    docker_bytes = sum(i.size_bytes for i in docker_items)
    total_bytes = proj_bytes + ai_bytes + pkg_bytes + docker_bytes

    stacks: dict[str, int] = {}
    for item in project_items:
        label = _stack_label_for_folder(item.folder_type)
        stacks[label] = stacks.get(label, 0) + item.size_bytes
    if pkg_bytes > 0:
        stacks["Global Caches"] = pkg_bytes
    if ai_bytes > 0:
        stacks["AI / ML Models"] = ai_bytes
    if docker_bytes > 0:
        stacks["Docker"] = docker_bytes

    return AuditSnapshot(
        timestamp=timestamp or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        roots=[str(r) for r in roots],
        total_reclaimable_bytes=total_bytes,
        disk_free_bytes=disk_free_bytes,
        disk_total_bytes=disk_total_bytes,
        categories={
            "Project Artifacts": proj_bytes,
            "Global Caches": pkg_bytes,
            "AI / ML Caches": ai_bytes,
            "Docker Unused": docker_bytes,
        },
        stacks=stacks,
    )


def _snapshot_from_dict(raw: dict[str, Any]) -> AuditSnapshot | None:
    try:
        raw_cats = raw.get("categories", {})
        categories = (
            {str(k): int(v) for k, v in raw_cats.items()} if isinstance(raw_cats, dict) else {}
        )
        raw_stacks = raw.get("stacks", {})
        stacks = (
            {str(k): int(v) for k, v in raw_stacks.items()} if isinstance(raw_stacks, dict) else {}
        )
        raw_roots = raw.get("roots", [])
        roots = [str(r) for r in raw_roots] if isinstance(raw_roots, list) else []
        free_val = raw.get("disk_free_bytes")
        total_val = raw.get("disk_total_bytes")
        return AuditSnapshot(
            timestamp=str(raw.get("timestamp", "")),
            roots=roots,
            total_reclaimable_bytes=int(raw.get("total_reclaimable_bytes", 0)),
            disk_free_bytes=int(free_val) if free_val is not None else None,
            disk_total_bytes=int(total_val) if total_val is not None else None,
            categories=categories,
            stacks=stacks,
        )
    except (TypeError, ValueError):
        return None


def _snapshot_to_dict(snapshot: AuditSnapshot) -> dict[str, Any]:
    return {
        "timestamp": snapshot.timestamp,
        "roots": list(snapshot.roots),
        "total_reclaimable_bytes": snapshot.total_reclaimable_bytes,
        "disk_free_bytes": snapshot.disk_free_bytes,
        "disk_total_bytes": snapshot.disk_total_bytes,
        "categories": dict(snapshot.categories),
        "stacks": dict(snapshot.stacks),
    }


def _read_snapshots_unlocked(path: Path) -> list[AuditSnapshot]:
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []
    snapshots: list[AuditSnapshot] = []
    for item in raw:
        if isinstance(item, dict):
            parsed = _snapshot_from_dict(item)
            if parsed is not None:
                snapshots.append(parsed)
    return snapshots


def load_audit_snapshots() -> list[AuditSnapshot]:
    """Load saved audit snapshots in chronological order."""
    path = get_audit_history_path()
    try:
        with _audit_file_lock(path):
            return _read_snapshots_unlocked(path)
    except OSError:
        return _read_snapshots_unlocked(path)


def record_audit_snapshot(snapshot: AuditSnapshot) -> AuditSnapshot:
    """Atomically append an audit snapshot to disk (retaining the latest 50)."""
    path = get_audit_history_path()
    try:
        with _audit_file_lock(path):
            existing = _read_snapshots_unlocked(path)
            existing.append(snapshot)
            trimmed = existing[-_MAX_AUDIT_SNAPSHOTS:]
            serialized = json.dumps([_snapshot_to_dict(s) for s in trimmed], indent=2)
            _atomic_write_text(path, serialized)
    except OSError:
        pass
    return snapshot


def _diff_buckets(previous: dict[str, int], current: dict[str, int]) -> list[AuditCategoryDiff]:
    keys = sorted(set(previous.keys()) | set(current.keys()))
    diffs: list[AuditCategoryDiff] = []
    for key in keys:
        prev_val = previous.get(key, 0)
        curr_val = current.get(key, 0)
        diffs.append(
            AuditCategoryDiff(
                category=key,
                previous_bytes=prev_val,
                current_bytes=curr_val,
                delta_bytes=curr_val - prev_val,
            )
        )
    diffs.sort(key=lambda d: (-abs(d.delta_bytes), -d.current_bytes, d.category))
    return diffs


def compare_audit_snapshots(
    previous: AuditSnapshot,
    current: AuditSnapshot,
) -> AuditComparison:
    """Compare two audit snapshots and identify growth or reduction per category and stack."""
    cat_diffs = _diff_buckets(previous.categories, current.categories)
    stack_diffs = _diff_buckets(previous.stacks, current.stacks)

    growing = [d for d in stack_diffs if d.delta_bytes > 0]
    fastest_growing = (
        max(growing, key=lambda d: d.delta_bytes).category if growing else None
    )

    return AuditComparison(
        previous_timestamp=previous.timestamp,
        current_timestamp=current.timestamp,
        total_previous_bytes=previous.total_reclaimable_bytes,
        total_current_bytes=current.total_reclaimable_bytes,
        total_delta_bytes=current.total_reclaimable_bytes - previous.total_reclaimable_bytes,
        categories=cat_diffs,
        stacks=stack_diffs,
        fastest_growing=fastest_growing,
    )


def format_signed_delta(delta_bytes: int) -> str:
    """Format a byte delta as '+2.7 GB', '-450.0 MB', or 'No change'."""
    if delta_bytes == 0:
        return "No change"
    sign = "+" if delta_bytes > 0 else "-"
    return f"{sign}{format_size(abs(delta_bytes))}"
