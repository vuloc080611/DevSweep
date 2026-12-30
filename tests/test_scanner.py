"""Unit tests for DevSweep models, size formatting, and directory scanner."""

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from devsweep.models import FolderType, ScanResult, ScanSummary
from devsweep.scanner import (
    calculate_dir_size,
    calculate_total_size,
    classify_folder,
    filter_by_max_size,
    filter_by_min_size,
    get_smart_home_roots,
    is_cleanable_folder,
    parse_folder_types,
    scan_directory,
    scan_paths,
    summarize_scan,
)
from devsweep.utils import format_size, parse_size


def test_format_size() -> None:
    """Verify human-readable byte formatting across size scales."""
    assert format_size(0) == "0 B"
    assert format_size(512) == "512 B"
    assert format_size(1024) == "1 KB"
    assert format_size(1536) == "1.5 KB"
    assert format_size(340 * 1024 * 1024) == "340 MB"
    assert format_size(int(1.5 * 1024**3)) == "1.5 GB"
    assert format_size(2 * 1024**4) == "2 TB"


def test_format_size_negative_raises() -> None:
    """Verify format_size rejects negative byte counts."""
    with pytest.raises(ValueError, match="non-negative"):
        format_size(-1)


def test_calculate_dir_size(tmp_path: Path) -> None:
    """Verify recursive byte calculation across nested files and empty directories."""
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    assert calculate_dir_size(empty_dir) == 0

    nested_dir = tmp_path / "project" / "sub"
    nested_dir.mkdir(parents=True)
    (tmp_path / "project" / "a.bin").write_bytes(b"a" * 120)
    (nested_dir / "b.bin").write_bytes(b"b" * 380)

    assert calculate_dir_size(tmp_path / "project") == 500


def test_calculate_dir_size_handles_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify calculate_dir_size returns 0 when directory cannot be scanned."""
    locked = tmp_path / "locked"
    locked.mkdir()

    real_scandir = os.scandir

    def fake_scandir(path: Path | str = ".") -> Any:
        if Path(path) == locked:
            raise PermissionError("Access denied")
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", fake_scandir)
    assert calculate_dir_size(locked) == 0


@pytest.mark.parametrize(
    ("folder_name", "expected_type"),
    [
        ("node_modules", FolderType.NODE_MODULES),
        (".venv", FolderType.VENV),
        ("venv", FolderType.VENV),
        ("target", FolderType.RUST_TARGET),
        ("dist", FolderType.DIST),
        ("build", FolderType.BUILD),
        ("__pycache__", FolderType.PYCACHE),
        (".next", FolderType.NEXT),
        (".nuxt", FolderType.NUXT),
        ("coverage", FolderType.COVERAGE),
        (".pytest_cache", FolderType.PYTEST_CACHE),
        (".gradle", FolderType.GRADLE),
        (".turbo", FolderType.TURBO),
        (".parcel-cache", FolderType.PARCEL_CACHE),
        (".mypy_cache", FolderType.MYPY_CACHE),
        (".ruff_cache", FolderType.RUFF_CACHE),
    ],
)
@pytest.mark.bare_names
def test_classify_and_is_cleanable_all_folder_types(
    tmp_path: Path, folder_name: str, expected_type: FolderType
) -> None:
    """Verify every supported cleanable folder name maps to its expected FolderType."""
    folder = tmp_path / folder_name
    folder.mkdir()

    assert is_cleanable_folder(folder) is True
    assert classify_folder(folder) == expected_type


@pytest.mark.parametrize(
    "marker_parts",
    [
        ("pyvenv.cfg",),
        ("Scripts", "python.exe"),
        ("bin", "python"),
    ],
)
def test_env_directory_classified_only_with_virtualenv_marker(
    tmp_path: Path, marker_parts: tuple[str, ...]
) -> None:
    """Verify `.env` directory is detected as virtualenv only when markers exist."""
    env_dir = tmp_path / ".env"
    marker = env_dir.joinpath(*marker_parts)
    marker.parent.mkdir(parents=True)
    marker.write_text("home = /usr/bin\n", encoding="utf-8")

    assert is_cleanable_folder(env_dir) is True
    assert classify_folder(env_dir) == FolderType.VENV


def test_non_cleanable_and_plain_env_ignored(tmp_path: Path) -> None:
    """Verify regular folders, `.env` files, and plain `.env` dirs are not cleanable."""
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    plain_env_dir = tmp_path / "other" / ".env"
    plain_env_dir.mkdir(parents=True)
    env_file = tmp_path / ".env"
    env_file.write_text("SECRET=123\n", encoding="utf-8")
    nm_file = tmp_path / "node_modules"
    nm_file.write_text("not a dir", encoding="utf-8")

    assert is_cleanable_folder(src_dir) is False
    assert is_cleanable_folder(plain_env_dir) is False
    assert is_cleanable_folder(env_file) is False
    assert is_cleanable_folder(nm_file) is False


def test_scan_directory_empty(tmp_path: Path) -> None:
    """Verify scanning an empty directory yields no results."""
    assert scan_directory(tmp_path) == []


@pytest.mark.bare_names
def test_scan_directory_filters_and_prunes_cleanable_folders(tmp_path: Path) -> None:
    """Verify scanner returns only cleanable folders and avoids nested double-counting."""
    js_app = tmp_path / "web_app"
    nm = js_app / "node_modules"
    nested_nm = nm / "pkg" / "node_modules"
    next_dir = js_app / ".next"
    nested_nm.mkdir(parents=True)
    next_dir.mkdir(parents=True)
    (js_app / "src").mkdir()
    (js_app / "src" / "index.ts").write_bytes(b"s" * 999)
    (nm / "top.js").write_bytes(b"t" * 100)
    (nested_nm / "inner.js").write_bytes(b"i" * 200)
    (next_dir / "cache.bin").write_bytes(b"c" * 50)

    py_app = tmp_path / "py_app"
    venv = py_app / ".venv"
    venv_cache = venv / "lib" / "__pycache__"
    app_cache = py_app / "pkg" / "__pycache__"
    pytest_cache = py_app / ".pytest_cache"
    venv_cache.mkdir(parents=True)
    app_cache.mkdir(parents=True)
    pytest_cache.mkdir(parents=True)
    (venv / "pyvenv.cfg").write_bytes(b"v" * 40)
    (venv_cache / "mod.pyc").write_bytes(b"p" * 60)
    (app_cache / "app.pyc").write_bytes(b"a" * 30)
    (pytest_cache / "state").write_bytes(b"q" * 20)

    results = scan_directory(tmp_path)
    by_path = {item.path: item for item in results}

    assert set(by_path.keys()) == {nm, next_dir, venv, app_cache, pytest_cache}
    assert by_path[nm].folder_type == FolderType.NODE_MODULES
    assert by_path[nm].size_bytes == 300
    assert by_path[next_dir].folder_type == FolderType.NEXT
    assert by_path[next_dir].size_bytes == 50
    assert by_path[venv].folder_type == FolderType.VENV
    assert by_path[venv].size_bytes == 100
    assert by_path[app_cache].folder_type == FolderType.PYCACHE
    assert by_path[app_cache].size_bytes == 30
    assert by_path[pytest_cache].folder_type == FolderType.PYTEST_CACHE
    assert by_path[pytest_cache].size_bytes == 20

    for item in results:
        assert isinstance(item.modified_time, datetime)
        assert item.modified_time.tzinfo == timezone.utc


@pytest.mark.bare_names
def test_scan_directory_skips_unreadable_subdirectory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify PermissionError on one folder does not abort scanning sibling folders."""
    readable_venv = tmp_path / "proj_a" / "venv"
    locked_nm = tmp_path / "proj_b" / "node_modules"
    readable_venv.mkdir(parents=True)
    locked_nm.mkdir(parents=True)
    (readable_venv / "data.bin").write_bytes(b"d" * 64)

    real_scandir = os.scandir

    def fake_scandir(path: Path | str = ".") -> Any:
        if Path(path) == locked_nm:
            raise PermissionError("Access denied")
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", fake_scandir)

    results = scan_directory(tmp_path)
    assert [item.path for item in results] == [readable_venv]
    assert results[0].folder_type == FolderType.VENV
    assert results[0].size_bytes == 64


def test_scan_directory_invalid_paths(tmp_path: Path) -> None:
    """Verify scan_directory rejects missing paths and regular files."""
    with pytest.raises(FileNotFoundError):
        scan_directory(tmp_path / "does_not_exist")

    file_path = tmp_path / "file.txt"
    file_path.write_text("hello", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        scan_directory(file_path)


def test_calculate_total_size_and_summary(tmp_path: Path) -> None:
    """Verify total size aggregation and ScanSummary creation."""
    now = datetime.now(tz=timezone.utc)
    items = [
        ScanResult(tmp_path / "node_modules", 100, FolderType.NODE_MODULES, now),
        ScanResult(tmp_path / ".venv", 250, FolderType.VENV, now),
    ]

    assert calculate_total_size(items) == 350
    summary = summarize_scan(items)
    assert isinstance(summary, ScanSummary)
    assert summary.total_size == 350
    assert summary.count == 2
    assert summary.items == items


@pytest.mark.bare_names
def test_scan_directory_ignores_vcs_and_ide_folders_by_default(tmp_path: Path) -> None:
    """Verify .git, .idea, and .vscode subtrees are skipped by default."""
    (tmp_path / ".git" / "node_modules").mkdir(parents=True)
    (tmp_path / ".idea" / "node_modules").mkdir(parents=True)
    (tmp_path / ".vscode" / "node_modules").mkdir(parents=True)
    app_nm = tmp_path / "app" / "node_modules"
    app_nm.mkdir(parents=True)

    default_results = scan_directory(tmp_path)
    assert [item.path for item in default_results] == [app_nm]

    unfiltered = scan_directory(tmp_path, use_default_ignores=False)
    assert len(unfiltered) == 4


@pytest.mark.bare_names
def test_scan_directory_max_depth(tmp_path: Path) -> None:
    """Verify max_depth limits directory recursion cleanly."""
    d1 = tmp_path / "dist"
    d2 = tmp_path / "app" / "node_modules"
    d3 = tmp_path / "org" / "app" / "target"
    d1.mkdir()
    d2.mkdir(parents=True)
    d3.mkdir(parents=True)

    assert scan_directory(tmp_path, max_depth=0) == []
    assert [r.path for r in scan_directory(tmp_path, max_depth=1)] == [d1]
    assert {r.path for r in scan_directory(tmp_path, max_depth=2)} == {d1, d2}
    assert {r.path for r in scan_directory(tmp_path, max_depth=None)} == {d1, d2, d3}

    with pytest.raises(ValueError, match="non-negative"):
        scan_directory(tmp_path, max_depth=-1)


@pytest.mark.bare_names
def test_scan_directory_exclude_patterns(tmp_path: Path) -> None:
    """Verify --exclude style patterns prune by folder name and relative path."""
    keep_nm = tmp_path / "app" / "node_modules"
    keep_build = tmp_path / "services" / "modern" / "build"
    skip_backup = tmp_path / "backup_app" / "node_modules"
    skip_vendor = tmp_path / "vendor" / "dist"
    skip_legacy = tmp_path / "services" / "legacy" / "build"
    skip_dist = tmp_path / "web" / "dist"

    for p in (keep_nm, keep_build, skip_backup, skip_vendor, skip_legacy, skip_dist):
        p.mkdir(parents=True)

    results = scan_directory(
        tmp_path,
        exclude_patterns=["*backup*", "vendor", "services/legacy", "dist"],
    )
    assert {r.path for r in results} == {keep_nm, keep_build}


@pytest.mark.bare_names
def test_scan_paths_multiple_roots_and_deduplication(tmp_path: Path) -> None:
    """Verify scan_paths combines multiple roots and deduplicates overlapping hits."""
    root_a = tmp_path / "work_a"
    root_b = tmp_path / "work_b"
    nm_a = root_a / "web" / "node_modules"
    dist_sub = root_a / "web" / "dist"
    venv_b = root_b / "api" / ".venv"
    nm_a.mkdir(parents=True)
    dist_sub.mkdir(parents=True)
    venv_b.mkdir(parents=True)

    results = scan_paths([root_a, root_b, root_a / "web"])
    assert {r.path for r in results} == {nm_a, dist_sub, venv_b}


@pytest.mark.bare_names
def test_smart_home_scan_prefers_project_dirs_and_skips_os_dirs(tmp_path: Path) -> None:
    """Verify smart home discovery targets common project folders and skips AppData."""
    fake_home = tmp_path / "home"
    proj_nm = fake_home / "Projects" / "web" / "node_modules"
    ws_venv = fake_home / "workspace" / "api" / ".venv"
    appdata_nm = fake_home / "AppData" / "Local" / "node_modules"
    proj_nm.mkdir(parents=True)
    ws_venv.mkdir(parents=True)
    appdata_nm.mkdir(parents=True)

    roots, used_common = get_smart_home_roots(fake_home)
    assert used_common is True
    assert {r.name for r in roots} == {"Projects", "workspace"}

    results = scan_paths([fake_home], smart_home=True, home_dir=fake_home)
    assert {r.path for r in results} == {proj_nm, ws_venv}

    excluded_ws = scan_paths(
        [fake_home], exclude_patterns=["workspace"], smart_home=True, home_dir=fake_home
    )
    assert [r.path for r in excluded_ws] == [proj_nm]


@pytest.mark.bare_names
def test_smart_home_fallback_skips_heavy_os_directories(tmp_path: Path) -> None:
    """Verify home fallback still excludes AppData/Library when no common dirs exist."""
    fake_home = tmp_path / "bare_home"
    custom_dist = fake_home / "custom" / "dist"
    appdata_nm = fake_home / "AppData" / "cache" / "node_modules"
    custom_dist.mkdir(parents=True)
    appdata_nm.mkdir(parents=True)

    roots, used_common = get_smart_home_roots(fake_home)
    assert used_common is False
    assert roots == [fake_home.resolve()]

    results = scan_paths([fake_home], smart_home=True, home_dir=fake_home)
    assert [r.path for r in results] == [custom_dist]


@pytest.mark.bare_names
def test_scan_directory_detects_additional_cache_dirs(tmp_path: Path) -> None:
    """Verify .gradle, .turbo, .parcel-cache, .mypy_cache, and .ruff_cache are scanned."""
    targets = {
        tmp_path / "android" / ".gradle": (FolderType.GRADLE, 120),
        tmp_path / "monorepo" / ".turbo": (FolderType.TURBO, 240),
        tmp_path / "frontend" / ".parcel-cache": (FolderType.PARCEL_CACHE, 360),
        tmp_path / "service" / ".mypy_cache": (FolderType.MYPY_CACHE, 180),
        tmp_path / "service" / ".ruff_cache": (FolderType.RUFF_CACHE, 90),
    }
    for folder, (_ftype, size) in targets.items():
        folder.mkdir(parents=True)
        (folder / "cache.bin").write_bytes(b"x" * size)

    results = scan_directory(tmp_path)
    by_path = {item.path: item for item in results}

    assert set(by_path.keys()) == set(targets.keys())
    for folder, (expected_type, expected_size) in targets.items():
        assert by_path[folder].folder_type == expected_type
        assert by_path[folder].size_bytes == expected_size


def test_parse_folder_types_supports_aliases_commas_and_rejects_invalid() -> None:
    """Verify parse_folder_types resolves canonical names, aliases, commas, and errors."""
    assert parse_folder_types(None) is None
    assert parse_folder_types([]) is None
    assert parse_folder_types(["node_modules", "pycache"]) == {
        FolderType.NODE_MODULES,
        FolderType.PYCACHE,
    }
    assert parse_folder_types([".venv,ruff_cache,NEXT", "gradle"]) == {
        FolderType.VENV,
        FolderType.RUFF_CACHE,
        FolderType.NEXT,
        FolderType.GRADLE,
    }

    with pytest.raises(ValueError, match="Unknown folder type"):
        parse_folder_types(["node_modules", "not_a_real_type"])


@pytest.mark.bare_names
def test_scan_directory_filters_by_folder_types_and_preserves_pruning(tmp_path: Path) -> None:
    """Verify folder_types filter returns only matching types without descending into skipped ones."""
    nm = tmp_path / "web" / "node_modules"
    venv = tmp_path / "api" / ".venv"
    venv_inner_pycache = venv / "lib" / "__pycache__"
    app_pycache = tmp_path / "api" / "app" / "__pycache__"
    dist = tmp_path / "web" / "dist"

    for p in (nm, venv_inner_pycache, app_pycache, dist):
        p.mkdir(parents=True)

    results = scan_directory(
        tmp_path,
        folder_types={FolderType.NODE_MODULES, FolderType.PYCACHE},
    )
    assert {item.path for item in results} == {nm, app_pycache}

def test_parse_size_valid_inputs() -> None:
    """Verify parse_size converts human-readable sizes into bytes."""
    assert parse_size("100") == 100
    assert parse_size("512B") == 512
    assert parse_size("1KB") == 1024
    assert parse_size("50MB") == 50 * 1024**2
    assert parse_size("1GB") == 1024**3
    assert parse_size("1.5 kb") == 1536
    assert parse_size("  2tb ") == 2 * 1024**4


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("10K", 10 * 1024),
        ("50M", 50 * 1024**2),
        ("1G", 1024**3),
        ("1T", 1024**4),
        ("1.5g", int(1.5 * 1024**3)),
        ("512KiB", 512 * 1024),
        ("128MiB", 128 * 1024**2),
        ("2GiB", 2 * 1024**3),
        ("1TiB", 1024**4),
        ("1.5 mib", int(1.5 * 1024**2)),
    ],
)
def test_parse_size_shorthand_and_iec_units(raw: str, expected: int) -> None:
    """Verify parse_size accepts shorthand (K/M/G/T) and IEC binary (KiB/MiB/GiB/TiB) units."""
    assert parse_size(raw) == expected


@pytest.mark.parametrize("raw", ["", "abc", "-5MB", "MB", "5 M B"])
def test_parse_size_invalid_format_raises(raw: str) -> None:
    """Verify parse_size rejects text that is not a number with an optional unit."""
    with pytest.raises(ValueError, match="Invalid size"):
        parse_size(raw)


def test_parse_size_unknown_unit_raises() -> None:
    """Verify parse_size rejects units it does not support."""
    with pytest.raises(ValueError, match="Unknown size unit"):
        parse_size("5XB")


def _make_result(name: str, size_bytes: int) -> ScanResult:
    """Build a ScanResult with the given name and size for filter tests."""
    return ScanResult(
        path=Path(name),
        size_bytes=size_bytes,
        folder_type="node_modules",
        modified_time=datetime.now(timezone.utc),
    )


def test_filter_by_min_size_keeps_results_at_or_above_threshold() -> None:
    """Verify filter_by_min_size keeps items whose size is at least the minimum."""
    results = [
        _make_result("small", 100),
        _make_result("medium", 5000),
        _make_result("large", 9000),
    ]
    kept = filter_by_min_size(results, 5000)
    assert [item.path.name for item in kept] == ["medium", "large"]


def test_filter_by_min_size_none_keeps_everything() -> None:
    """Verify a missing minimum returns every result without changing the input."""
    results = [_make_result("small", 100), _make_result("large", 9000)]
    kept = filter_by_min_size(results, None)
    assert kept == results
    assert kept is not results


def test_filter_by_min_size_above_all_returns_empty() -> None:
    """Verify a minimum larger than every result returns an empty list."""
    results = [_make_result("small", 100), _make_result("large", 9000)]
    assert filter_by_min_size(results, 10_000) == []


def test_filter_by_max_size_keeps_results_at_or_below_threshold() -> None:
    """Verify filter_by_max_size keeps items whose size is at most the maximum."""
    results = [
        _make_result("small", 100),
        _make_result("medium", 5000),
        _make_result("large", 9000),
    ]
    kept = filter_by_max_size(results, 5000)
    assert [item.path.name for item in kept] == ["small", "medium"]


def test_filter_by_max_size_none_keeps_everything() -> None:
    """Verify a missing maximum returns every result without changing the input."""
    results = [_make_result("small", 100), _make_result("large", 9000)]
    kept = filter_by_max_size(results, None)
    assert kept == results
    assert kept is not results


def test_filter_by_max_size_below_all_returns_empty() -> None:
    """Verify a maximum smaller than every result returns an empty list."""
    results = [_make_result("small", 100), _make_result("large", 9000)]
    assert filter_by_max_size(results, 50) == []
