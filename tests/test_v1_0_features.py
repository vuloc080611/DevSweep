"""Comprehensive tests for DevSweep v1.0.0 features across all 7 pillars."""

from __future__ import annotations

import csv
import io
import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from rich.console import Console
from typer.testing import CliRunner

import devsweep
from devsweep.caches import (
    clean_huggingface_repos,
    parse_ollama_list_output,
    remove_ollama_models,
    scan_global_caches,
    scan_huggingface_repos,
)
from devsweep.cleaner import delete_folders, validate_deletion_target
from devsweep.cli import app
from devsweep.config import validate_config_file
from devsweep.doctor import DoctorCheck, run_doctor_checks
from devsweep.errors import ConfigValidationError, DevSweepError, ExitCode
from devsweep.models import (
    SCHEMA_VERSION,
    CacheCategory,
    CustomRule,
    DockerResource,
    DockerResourceType,
    FolderType,
    GlobalCacheItem,
    OllamaModel,
    ScanResult,
)
from devsweep.reports import (
    format_audit_csv,
    format_audit_markdown,
    format_docker_results_csv,
    format_docker_results_markdown,
    format_global_caches_csv,
    format_global_caches_markdown,
    format_scan_results_csv,
    format_scan_results_markdown,
    normalize_export_format,
)
from devsweep.scanner import (
    get_active_venv_paths,
    is_active_virtualenv,
    is_git_repo_dirty,
    scan_directory,
)
from devsweep.schema import VALID_SCHEMA_TARGETS, get_json_schema
from devsweep.tui import TuiState, UniversalTuiState, render_tui, render_universal_tui

runner = CliRunner()


def _make_file(path: Path, size: int = 128) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def _render_str(renderable: object) -> str:
    console = Console(file=io.StringIO(), no_color=True, width=120)
    console.print(renderable)
    buf = console.file
    assert isinstance(buf, io.StringIO)
    return buf.getvalue()


# ---- 1. Exit Codes, Errors & Public Python SDK ----


def test_exit_codes_and_error_hierarchy() -> None:
    """Verify deterministic exit code contract and custom exception hierarchy."""
    assert int(ExitCode.SUCCESS) == 0
    assert int(ExitCode.ERROR) == 1
    assert int(ExitCode.USAGE_ERROR) == 2
    assert int(ExitCode.CONFIG_ERROR) == 3
    assert int(ExitCode.EXTERNAL_TOOL_ERROR) == 4
    assert int(ExitCode.THRESHOLD_EXCEEDED) == 10

    err = DevSweepError("boom", hint="check setup")
    assert err.exit_code == ExitCode.ERROR
    assert err.hint == "check setup"
    assert str(err) == "boom"

    cfg_err = ConfigValidationError("bad config", errors=["key x invalid"])
    assert cfg_err.exit_code == ExitCode.CONFIG_ERROR
    assert cfg_err.errors == ["key x invalid"]


def test_public_python_sdk_exports_and_py_typed() -> None:
    """Verify typed public SDK exports and PEP 561 py.typed marker."""
    expected_symbols = [
        "__version__",
        "SCHEMA_VERSION",
        "ExitCode",
        "scan_paths",
        "scan_directory",
        "delete_folders",
        "scan_global_caches",
        "scan_docker_resources",
        "list_ollama_models",
        "scan_huggingface_repos",
        "load_config",
        "validate_config_file",
    ]
    for sym in expected_symbols:
        assert hasattr(devsweep, sym), f"Missing public SDK symbol: {sym}"

    py_typed = Path(devsweep.__file__).resolve().parent / "py.typed"
    assert py_typed.is_file()


# ---- 2. Strict Config Validation & Custom Rules ----


def test_validate_config_file_accepts_full_v1_config(tmp_path: Path) -> None:
    """Verify valid v1.0 devsweep.toml with [[custom_rules]] parses cleanly."""
    cfg_path = tmp_path / "devsweep.toml"
    cfg_path.write_text(
        """
[clean]
trash = true
older_than = "30d"
min_size = "10MB"
max_size = "2GB"
sort = "age"
max_depth = 5
exclude = ["important-*"]
exclude_types = ["venv"]

[scan]
protect_recent = "7d"
strict_markers = true
include_tracked = false
include_active_venv = false
skip_dirty = true

[docker]
include_named_volumes = false

[[custom_rules]]
name = "unity"
dirs = ["Library", "Temp"]
markers = ["ProjectSettings"]
""",
        encoding="utf-8",
    )
    cfg = validate_config_file(cfg_path)
    assert cfg.trash is True
    assert cfg.older_than == "30d"
    assert cfg.protect_recent == "7d"
    assert cfg.min_size == "10MB"
    assert cfg.max_size == "2GB"
    assert cfg.sort == "age"
    assert cfg.max_depth == 5
    assert cfg.exclude == ["important-*"]
    assert cfg.exclude_types == ["venv"]
    assert cfg.strict_markers is True
    assert cfg.skip_dirty is True
    assert len(cfg.custom_rules) == 1
    assert cfg.custom_rules[0] == CustomRule(
        name="unity", dirs=("Library", "Temp"), markers=("ProjectSettings",)
    )


@pytest.mark.parametrize(
    "bad_toml",
    [
        "this is [not valid toml",
        "[unknown_section]\nfoo = 1\n",
        "[clean]\nunknown_key = true\n",
        "[clean]\ntrash = 'yes'\n",
        "[clean]\nsort = 'random'\n",
        "[clean]\nmax_depth = -2\n",
        "[clean]\nolder_than = 'notaduration'\n",
        "[clean]\nmin_size = 'not_a_size'\n",
        "[clean]\nmax_size = 'badsize'\n",
        "[scan]\nprotect_recent = 'bogus'\n",
        "[clean]\nexclude = 'not_a_list'\n",
        "[clean]\nexclude_types = 'not_a_list'\n",
        "[clean]\nmin_size = '500MB'\nmax_size = '10MB'\n",
        "[[custom_rules]]\nname = ''\ndirs = ['tmp']\n",
        "[[custom_rules]]\nname = 'x'\ndirs = []\n",
        "[[custom_rules]]\nname = 'x'\ndirs = ['a']\nunknown_field = 1\n",
    ],
)
def test_validate_config_file_rejects_invalid_configs(tmp_path: Path, bad_toml: str) -> None:
    """Verify strict validator rejects malformed TOML, bad types, and unknown keys."""
    cfg_path = tmp_path / "devsweep.toml"
    cfg_path.write_text(bad_toml, encoding="utf-8")
    with pytest.raises(ConfigValidationError) as exc_info:
        validate_config_file(cfg_path)
    assert exc_info.value.exit_code == ExitCode.CONFIG_ERROR


def test_cli_config_validate_and_show(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify `devsweep config validate` exit codes (0 valid, 3 invalid) and `config show`."""
    monkeypatch.chdir(tmp_path)

    # No config file present -> built-in defaults are valid
    res_none = runner.invoke(app, ["config", "validate"])
    assert res_none.exit_code == 0

    good = tmp_path / "good.toml"
    good.write_text("[clean]\ntrash = true\nmax_size = '500MB'\n", encoding="utf-8")
    res_ok = runner.invoke(app, ["config", "validate", str(good)])
    assert res_ok.exit_code == 0
    assert "valid" in res_ok.stdout.lower()

    bad = tmp_path / "bad.toml"
    bad.write_text("[clean]\ntrash = 123\n", encoding="utf-8")
    res_bad = runner.invoke(app, ["config", "validate", str(bad)])
    assert res_bad.exit_code == int(ExitCode.CONFIG_ERROR)

    (tmp_path / "devsweep.toml").write_text(
        "[scan]\nprotect_recent = '3d'\nskip_dirty = true\n",
        encoding="utf-8",
    )
    res_show = runner.invoke(app, ["config", "show"])
    assert res_show.exit_code == 0
    assert "protect_recent:" in res_show.stdout
    assert "skip_dirty:" in res_show.stdout
    assert "custom_rules:" in res_show.stdout


# ---- 3. Active Virtualenv Guard & Dirty Git Repo Guard & Protect Recent ----


def test_active_virtualenv_guard_in_scanner_and_cleaner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify active VIRTUAL_ENV is protected in both scanner and cleaner by default."""
    venv_dir = tmp_path / "proj" / ".venv"
    _make_file(venv_dir / "pyvenv.cfg", 32)
    _make_file(venv_dir / "lib" / "pkg.py", 256)

    monkeypatch.setenv("VIRTUAL_ENV", str(venv_dir))
    active_paths = get_active_venv_paths()
    assert venv_dir.resolve() in active_paths
    assert is_active_virtualenv(venv_dir)

    skipped_active: list[Path] = []
    results = scan_directory(tmp_path, skip_active_venv=True, skipped_active_venvs=skipped_active)
    assert results == []
    assert venv_dir in skipped_active

    # Opt-in reveals it in scan
    included = scan_directory(tmp_path, skip_active_venv=False)
    assert any(item.path == venv_dir for item in included)

    # Cleaner blocks deleting active virtualenv by default
    is_valid, reason = validate_deletion_target(
        venv_dir, allowed_roots=[tmp_path], require_cleanable=True
    )
    assert is_valid is False
    assert reason is not None
    assert "active" in reason.lower()

    del_res = delete_folders([venv_dir], allowed_roots=[tmp_path], require_cleanable=True)
    assert del_res.deleted_count == 0
    assert del_res.skipped_count == 1
    assert venv_dir.exists()

    # CLI shows active env guard notice
    cli_res = runner.invoke(app, ["scan", str(tmp_path), "--no-color"])
    assert cli_res.exit_code == 0
    assert "Active env guard" in cli_res.stdout


@pytest.mark.bare_names
def test_git_dirty_repo_guard_and_protect_recent(tmp_path: Path) -> None:
    """Verify `--skip-dirty` protects dirty git repos and `--protect-recent` excludes active work."""
    repo = tmp_path / "dirty_app"
    repo.mkdir()
    _make_file(repo / "package.json", 20)
    _make_file(repo / "node_modules" / "pkg.js", 512)

    git_init = subprocess.run(
        ["git", "init"], cwd=repo, capture_output=True, text=True, check=False
    )
    if git_init.returncode != 0:
        pytest.skip("git CLI not available")

    # Untracked package.json makes repo dirty
    assert is_git_repo_dirty(repo / "node_modules") is True
    skipped_dirty: list[Path] = []
    res_skip = scan_directory(tmp_path, skip_dirty=True, skipped_dirty=skipped_dirty)
    assert res_skip == []
    assert (repo / "node_modules") in skipped_dirty

    cli_dirty = runner.invoke(app, ["scan", str(tmp_path), "--skip-dirty", "--no-color"])
    assert cli_dirty.exit_code == 0
    assert "Dirty repo guard" in cli_dirty.stdout

    # Test --protect-recent: one old project (60d ago) vs one recent project (now)
    recent_proj = tmp_path / "recent_app"
    _make_file(recent_proj / "node_modules" / "a.js", 512)
    old_proj = tmp_path / "old_app"
    old_nm = old_proj / "node_modules"
    old_file = _make_file(old_nm / "b.js", 512)
    old_ts = time.time() - 60 * 86400
    os.utime(old_file, (old_ts, old_ts))
    os.utime(old_nm, (old_ts, old_ts))
    os.utime(old_proj, (old_ts, old_ts))

    res_prot = runner.invoke(
        app,
        ["scan", str(tmp_path), "--protect-recent", "7d", "--json"],
    )
    assert res_prot.exit_code == 0
    payload = json.loads(res_prot.stdout)
    paths_found = [item["path"] for item in payload["items"]]
    assert any("old_app" in p for p in paths_found)
    assert not any("recent_app" in p for p in paths_found)


# ---- 4. Expanded 42+ Developer Stacks & [[custom_rules]] ----


@pytest.mark.bare_names
def test_new_v1_stacks_detection_and_marker_safety(tmp_path: Path) -> None:
    """Verify new v1.0 stacks detect accurately and enforce marker safety on ambiguous dirs."""
    # Unconditional new stacks
    _make_file(tmp_path / "nx_app" / ".nx" / "cache.bin", 100)
    _make_file(tmp_path / "docs_app" / ".docusaurus" / "routes.js", 100)
    _make_file(tmp_path / "ui_app" / "storybook-static" / "index.html", 100)
    _make_file(tmp_path / "e2e_app" / "playwright-report" / "index.html", 100)
    _make_file(tmp_path / "e2e_app" / "test-results" / "trace.zip", 100)
    _make_file(tmp_path / "zig_app" / ".zig-cache" / "o.bin", 100)
    _make_file(tmp_path / "hs_app" / ".stack-work" / "h.o", 100)
    _make_file(tmp_path / "cabal_app" / "dist-newstyle" / "c.o", 100)
    _make_file(tmp_path / "cdk_app" / "cdk.out" / "stack.json", 100)
    _make_file(tmp_path / "sam_app" / ".aws-sam" / "template.yaml", 100)
    _make_file(tmp_path / "sls_app" / ".serverless" / "pkg.zip", 100)

    # Marker-required new stacks WITH valid markers
    _make_file(tmp_path / "zig_app" / "build.zig", 20)
    _make_file(tmp_path / "zig_app" / "zig-out" / "bin.exe", 100)
    _make_file(tmp_path / "ex_app" / "mix.exs", 20)
    _make_file(tmp_path / "ex_app" / "_build" / "dev.beam", 100)
    _make_file(tmp_path / "ex_app" / "deps" / "plug.ex", 100)
    _make_file(tmp_path / "cpp_app" / "CMakeLists.txt", 20)
    _make_file(tmp_path / "cpp_app" / "cmake-build-debug" / "app.o", 100)
    _make_file(tmp_path / "ios_app" / "Podfile", 20)
    _make_file(tmp_path / "ios_app" / "Pods" / "AFNetworking.h", 100)
    _make_file(tmp_path / "game_app" / "project.godot", 20)
    _make_file(tmp_path / "game_app" / ".godot" / "shader.cache", 100)

    # Marker-required dirs WITHOUT markers must NOT be matched
    _make_file(tmp_path / "random_dir" / "zig-out" / "keep.txt", 100)
    _make_file(tmp_path / "random_dir" / "_build" / "keep.txt", 100)
    _make_file(tmp_path / "random_dir" / "Pods" / "keep.txt", 100)
    _make_file(tmp_path / "random_dir" / "cmake-build-release" / "keep.txt", 100)

    results = scan_directory(tmp_path)
    found_types = {r.folder_type for r in results}
    found_paths = {r.path for r in results}

    for expected_ft in (
        FolderType.NX,
        FolderType.DOCUSAURUS,
        FolderType.STORYBOOK,
        FolderType.PLAYWRIGHT_REPORT,
        FolderType.TEST_RESULTS,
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
    ):
        assert expected_ft in found_types, f"Expected stack {expected_ft} to be detected"

    assert (tmp_path / "random_dir" / "zig-out") not in found_paths
    assert (tmp_path / "random_dir" / "_build") not in found_paths
    assert (tmp_path / "random_dir" / "Pods") not in found_paths
    assert (tmp_path / "random_dir" / "cmake-build-release") not in found_paths


def test_custom_rules_end_to_end_scan_and_clean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify [[custom_rules]] in devsweep.toml works through scan and clean."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "devsweep.toml").write_text(
        """
[[custom_rules]]
name = "unity"
dirs = ["Library"]
markers = ["ProjectSettings"]
""",
        encoding="utf-8",
    )
    _make_file(tmp_path / "mygame" / "ProjectSettings" / "settings.asset", 10)
    lib_dir = tmp_path / "mygame" / "Library"
    _make_file(lib_dir / "cache.dat", 512)
    # Without marker, Library should not match
    unmarked_lib = tmp_path / "other" / "Library"
    _make_file(unmarked_lib / "doc.txt", 512)

    scan_res = runner.invoke(app, ["scan", str(tmp_path), "--json"])
    assert scan_res.exit_code == 0
    data = json.loads(scan_res.stdout)
    assert data["count"] == 1
    assert data["items"][0]["folder_type"] == "custom:unity"

    clean_res = runner.invoke(app, ["clean", str(tmp_path), "--yes"])
    assert clean_res.exit_code == 0
    assert not lib_dir.exists()
    assert unmarked_lib.exists()


# ---- 5. Expanded Global Caches, Ollama Per-Model & HuggingFace Per-Repo ----


def test_expanded_global_caches_detection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify newly added v1.0 global caches (Poetry, Conda, Zig, IDE, macOS) are discovered."""
    home = tmp_path / "home"
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / ".cache"))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    # Linux XDG paths
    _make_file(home / ".cache" / "pypoetry" / "artifacts" / "a.whl", 200)
    _make_file(home / ".conda" / "pkgs" / "pkg.tar.bz2", 200)
    _make_file(home / ".cache" / "pipenv" / "p.whl", 200)
    _make_file(home / ".cache" / "composer" / "c.zip", 200)
    _make_file(home / ".pub-cache" / "dart.tar.gz", 200)
    _make_file(home / ".cache" / "zig" / "z.o", 200)
    _make_file(home / ".cache" / "pre-commit" / "env.bin", 200)
    _make_file(home / ".config" / "Code" / "CachedData" / "code.bin", 200)
    _make_file(home / ".config" / "Cursor" / "CachedData" / "cur.bin", 200)
    _make_file(home / ".cache" / "JetBrains" / "idx.dat", 200)

    linux_items = scan_global_caches(home_dir=home, platform="linux")
    linux_ids = {i.cache_id for i in linux_items}
    for cid in (
        "poetry",
        "conda",
        "pipenv",
        "composer",
        "dart_pub",
        "zig",
        "pre_commit",
        "vscode_cache",
        "cursor_cache",
        "jetbrains_cache",
    ):
        assert cid in linux_ids, f"Missing global cache {cid}"

    # macOS extras
    _make_file(home / "Library" / "Caches" / "CocoaPods" / "pod.tar", 200)
    _make_file(home / "Library" / "Caches" / "org.swift.swiftpm" / "spm.git", 200)
    mac_items = scan_global_caches(home_dir=home, platform="darwin")
    mac_ids = {i.cache_id for i in mac_items}
    assert "cocoapods" in mac_ids
    assert "swiftpm" in mac_ids


def test_ollama_parsing_removal_and_cli() -> None:
    """Verify Ollama list parsing, safe `ollama rm`, and CLI subcommands."""
    sample_stdout = (
        "NAME                    ID              SIZE      MODIFIED\n"
        "llama3:8b               365c0bd3c000    4.7 GB    2 weeks ago\n"
        "nomic-embed-text:latest 0a109f422b47    274 MB    3 days ago\n"
    )
    models = parse_ollama_list_output(sample_stdout)
    assert len(models) == 2
    assert models[0].name == "llama3:8b"
    assert models[0].size_bytes > models[1].size_bytes

    mock_ok = MagicMock(returncode=0, stdout="deleted", stderr="")
    with patch("devsweep.caches.subprocess.run", return_value=mock_ok) as mock_run:
        removed, failed, reclaimed = remove_ollama_models([models[0]], dry_run=False)
        assert len(removed) == 1
        assert failed == []
        assert reclaimed == models[0].size_bytes
        mock_run.assert_called_once()
        assert mock_run.call_args[0][0] == ["ollama", "rm", "llama3:8b"]

    # CLI list --json
    with (
        patch("devsweep.cli.check_ollama_available", return_value=(True, None)),
        patch("devsweep.cli.list_ollama_models", return_value=models),
    ):
        res_list = runner.invoke(app, ["global", "ollama", "list", "--json"])
        assert res_list.exit_code == 0
        payload = json.loads(res_list.stdout)
        assert payload["schema_version"] == SCHEMA_VERSION
        assert payload["count"] == 2

    # CLI unavailable -> ExitCode.EXTERNAL_TOOL_ERROR (4)
    with patch("devsweep.cli.check_ollama_available", return_value=(False, "not installed")):
        res_unavail = runner.invoke(app, ["global", "ollama", "list"])
        assert res_unavail.exit_code == int(ExitCode.EXTERNAL_TOOL_ERROR)

    # CLI clean specific model
    with (
        patch("devsweep.cli.check_ollama_available", return_value=(True, None)),
        patch("devsweep.cli.list_ollama_models", return_value=models),
        patch(
            "devsweep.cli.remove_ollama_models",
            return_value=([models[0]], [], models[0].size_bytes),
        ),
        patch("devsweep.cli.record_sweep"),
    ):
        res_clean = runner.invoke(app, ["global", "ollama", "clean", "llama3:8b", "--yes"])
        assert res_clean.exit_code == 0
        assert "Removed 1 Ollama model" in res_clean.stdout


def test_huggingface_granular_scan_clean_and_cli(tmp_path: Path) -> None:
    """Verify HuggingFace Hub per-repo scan, clean, and CLI subcommands."""
    hub = tmp_path / "hub"
    _make_file(hub / "models--meta-llama--Llama-3-8B" / "weights.bin", 1024)
    _make_file(hub / "datasets--squad--v2" / "data.parquet", 256)
    _make_file(hub / "spaces--user--demo" / "app.py", 64)

    repos = scan_huggingface_repos(hub_dir=hub)
    assert len(repos) == 3
    assert repos[0].repo_id == "meta-llama/Llama-3-8B"
    assert repos[0].repo_type == "model"
    assert {r.repo_type for r in repos} == {"model", "dataset", "space"}

    with patch("devsweep.cli.scan_huggingface_repos", return_value=repos):
        res_json = runner.invoke(app, ["global", "hf", "scan", "--json"])
        assert res_json.exit_code == 0
        data = json.loads(res_json.stdout)
        assert data["schema_version"] == SCHEMA_VERSION
        assert data["count"] == 3

    cleaned, failed, reclaimed = clean_huggingface_repos([repos[0]], dry_run=False, use_trash=False)
    assert len(cleaned) == 1
    assert failed == []
    assert reclaimed == 1024
    assert not (hub / "models--meta-llama--Llama-3-8B").exists()
    assert (hub / "datasets--squad--v2").exists()


# ---- 6. 4-Tab Universal TUI, Inspector & Help Overlay ----


def test_tui_inspector_help_and_universal_4_tabs(tmp_path: Path) -> None:
    """Verify `i` Inspector, `?` Help overlay, and 4-tab UniversalTuiState navigation."""
    now = datetime.now(tz=timezone.utc)
    proj = ScanResult(
        path=tmp_path / "app" / "node_modules",
        size_bytes=2048,
        folder_type=FolderType.NODE_MODULES,
        modified_time=now,
    )
    glob = GlobalCacheItem(
        cache_id="pip",
        name="pip HTTP Cache",
        category=CacheCategory.PACKAGE_MANAGER,
        path=tmp_path / "pip",
        size_bytes=4096,
        description="pip wheels",
    )
    dock = DockerResource(
        resource_id="img123",
        name="dangling:latest",
        resource_type=DockerResourceType.IMAGE,
        size_bytes=8192,
        status="dangling",
    )
    olla = OllamaModel(name="llama3:8b", model_id="abc123", size_bytes=16384, modified="2d ago")

    # Single-tab Inspector & Help
    single = TuiState(all_items=[proj], base_path=tmp_path)
    assert single.show_inspector is False
    single.handle_key("i")
    assert single.show_inspector is True
    single.handle_key("?")
    assert single.show_help is True
    rendered_single = _render_str(render_tui(single))
    assert "Inspector" in rendered_single
    assert "Keyboard Shortcuts" in rendered_single

    # 4-tab Universal TUI
    uni = UniversalTuiState(
        project_items=[proj],
        global_items=[glob],
        docker_items=[dock],
        ollama_items=[olla],
        base_path=tmp_path,
    )
    assert uni.active_tab == 0
    uni.handle_key("SPACE")  # Select project
    uni.handle_key("TAB")
    assert uni.active_tab == 1
    uni.handle_key("a")  # Select all global caches
    uni.handle_key("3")
    assert uni.active_tab == 2
    uni.handle_key("SPACE")  # Select docker
    uni.handle_key("4")
    assert uni.active_tab == 3
    uni.handle_key("SPACE")  # Select ollama
    uni.handle_key("i")
    uni.handle_key("?")
    assert uni.total_selected_count == 4
    assert uni.total_selected_bytes == 2048 + 4096 + 8192 + 16384

    rendered_uni = _render_str(render_universal_tui(uni))
    assert "DevSweep Universal TUI" in rendered_uni
    assert "Inspector" in rendered_uni
    assert "llama3:8b" in rendered_uni

    uni.handle_key("t")
    assert uni.use_trash is False
    assert uni.handle_key("ENTER") is False
    assert uni.confirmed is True


def test_cli_tui_all_dry_run(tmp_path: Path) -> None:
    """Verify `devsweep tui --all --dry-run` wires all 4 categories cleanly."""
    _make_file(tmp_path / "web" / "node_modules" / "x.js", 512)
    now = datetime.now(tz=timezone.utc)
    fake_proj = [
        ScanResult(
            path=tmp_path / "web" / "node_modules",
            size_bytes=512,
            folder_type=FolderType.NODE_MODULES,
            modified_time=now,
        )
    ]
    with (
        patch("devsweep.cli.scan_global_caches", return_value=[]),
        patch("devsweep.cli.check_docker_available", return_value=(False, "off")),
        patch("devsweep.cli.check_ollama_available", return_value=(False, "off")),
        patch(
            "devsweep.cli.run_universal_tui",
            return_value=(fake_proj, [], [], [], True),
        ),
    ):
        res = runner.invoke(app, ["tui", str(tmp_path), "--all", "--dry-run", "--no-color"])
        assert res.exit_code == 0
        assert "Dry-run selection: 1 item(s)" in res.stdout


# ---- 7. Reports (Markdown & CSV), Doctor, Check & Schema ----


@pytest.mark.bare_names
def test_markdown_and_csv_exporters_and_cli_format(tmp_path: Path) -> None:
    """Verify Markdown & CSV report formatters and `--format md|csv --output` CLI support."""
    assert normalize_export_format("markdown") == "md"
    assert normalize_export_format(None, json_flag=True) == "json"
    with pytest.raises(ValueError, match="Unknown format"):
        normalize_export_format("xml")

    _make_file(tmp_path / "proj" / "node_modules" / "a.js", 256)
    md_out = tmp_path / "scan.md"
    csv_out = tmp_path / "scan.csv"

    res_md = runner.invoke(app, ["scan", str(tmp_path), "--format", "md", "--output", str(md_out)])
    assert res_md.exit_code == 0
    md_text = md_out.read_text(encoding="utf-8")
    assert "# DevSweep Scan Report" in md_text
    assert "| Path | Type | Age | Size |" in md_text

    res_csv = runner.invoke(
        app, ["scan", str(tmp_path), "--format", "csv", "--output", str(csv_out)]
    )
    assert res_csv.exit_code == 0
    rows = list(csv.reader(io.StringIO(csv_out.read_text(encoding="utf-8"))))
    assert rows[0] == ["path", "folder_type", "size_bytes", "size_human", "activity_time"]
    assert len(rows) == 2

    # Direct unit tests for docker/global/audit markdown & csv helpers
    now = datetime.now(tz=timezone.utc)
    sr = [ScanResult(tmp_path / "nm", 100, FolderType.NODE_MODULES, now)]
    gc = [GlobalCacheItem("pip", "pip", CacheCategory.PACKAGE_MANAGER, tmp_path / "p", 200, "d")]
    dr = [DockerResource("id1", "img", DockerResourceType.IMAGE, 300, "dangling")]

    assert "# DevSweep Scan Report" in format_scan_results_markdown(sr)
    assert "folder_type" in format_scan_results_csv(sr)
    assert "# DevSweep Docker Scan Report" in format_docker_results_markdown(dr)
    assert "resource_id" in format_docker_results_csv(dr)
    assert "# DevSweep Global & AI Caches Report" in format_global_caches_markdown(gc)
    assert "cache_id" in format_global_caches_csv(gc)
    assert "# DevSweep Disk Audit Report" in format_audit_markdown(
        project_items=sr, global_items=gc, docker_items=dr, docker_available=True,
        disk_free_bytes=1000, disk_total_bytes=2000,
    )
    assert "reclaimable_bytes" in format_audit_csv(
        project_items=sr, global_items=gc, docker_items=dr
    )

    # Audit & Global CLI --format md/csv
    with (
        patch("devsweep.cli.scan_global_caches", return_value=gc),
        patch("devsweep.cli.check_docker_available", return_value=(True, None)),
        patch("devsweep.cli.scan_docker_resources", return_value=dr),
    ):
        a_md = runner.invoke(app, ["audit", str(tmp_path), "--format", "md"])
        assert a_md.exit_code == 0
        assert "# DevSweep Disk Audit Report" in a_md.stdout

        g_csv = runner.invoke(app, ["global", "scan", "--format", "csv"])
        assert g_csv.exit_code == 0
        assert "cache_id,name,category" in g_csv.stdout

        d_md = runner.invoke(app, ["docker", "scan", "--format", "md"])
        assert d_md.exit_code == 0
        assert "# DevSweep Docker Scan Report" in d_md.stdout


@pytest.mark.bare_names
def test_doctor_check_and_schema_commands(tmp_path: Path) -> None:
    """Verify `devsweep doctor`, `devsweep check --fail`, and `devsweep schema`."""
    # Doctor
    with (
        patch("devsweep.doctor.check_docker_available", return_value=(False, "not running")),
        patch("devsweep.doctor.check_ollama_available", return_value=(False, "not installed")),
    ):
        checks = run_doctor_checks(cwd=tmp_path)
        assert any(isinstance(c, DoctorCheck) and c.name == "Python & OS" for c in checks)

    with patch(
        "devsweep.cli.run_doctor_checks",
        return_value=[DoctorCheck("Python & OS", "ok", "Python 3.12")],
    ):
        doc_table = runner.invoke(app, ["doctor", "--no-color"])
        assert doc_table.exit_code == 0
        assert "DevSweep Environment Doctor" in doc_table.stdout

        doc_json = runner.invoke(app, ["doctor", "--json"])
        assert doc_json.exit_code == 0
        doc_payload = json.loads(doc_json.stdout)
        assert doc_payload["schema_version"] == SCHEMA_VERSION
        assert doc_payload["healthy"] is True

    # Check (budget threshold & exit code 10)
    _make_file(tmp_path / "big" / "node_modules" / "bundle.js", 2048)
    chk_fail = runner.invoke(
        app, ["check", str(tmp_path), "--warn-above", "1KB", "--fail", "--json"]
    )
    assert chk_fail.exit_code == int(ExitCode.THRESHOLD_EXCEEDED)
    chk_data = json.loads(chk_fail.stdout)
    assert chk_data["schema_version"] == SCHEMA_VERSION
    assert chk_data["exceeded"] is True

    chk_pass = runner.invoke(
        app, ["check", str(tmp_path), "--warn-above", "10MB", "--fail", "--no-color"]
    )
    assert chk_pass.exit_code == 0
    assert "PASS" in chk_pass.stdout

    # Schema (all 6 targets + file output + invalid target)
    for target in VALID_SCHEMA_TARGETS:
        parsed = json.loads(get_json_schema(target))
        assert parsed["$schema"] == "https://json-schema.org/draft/2020-12/schema"

    schema_file = tmp_path / "config.schema.json"
    sch_res = runner.invoke(
        app, ["schema", "--target", "config", "--output", str(schema_file)]
    )
    assert sch_res.exit_code == 0
    assert "$schema" in schema_file.read_text(encoding="utf-8")

    sch_bad = runner.invoke(app, ["schema", "--target", "nonexistent"])
    assert sch_bad.exit_code == 1


def test_all_json_outputs_include_schema_version(tmp_path: Path) -> None:
    """Verify every JSON command embeds `schema_version: '1.0'`."""
    _make_file(tmp_path / "app" / "node_modules" / "index.js", 64)

    scan_json = json.loads(runner.invoke(app, ["scan", str(tmp_path), "--json"]).stdout)
    assert scan_json["schema_version"] == SCHEMA_VERSION

    stats_json = json.loads(runner.invoke(app, ["stats", "--json"]).stdout)
    assert stats_json["schema_version"] == SCHEMA_VERSION

    with (
        patch("devsweep.cli.scan_global_caches", return_value=[]),
        patch("devsweep.cli.check_docker_available", return_value=(True, None)),
        patch("devsweep.cli.scan_docker_resources", return_value=[]),
    ):
        audit_json = json.loads(runner.invoke(app, ["audit", str(tmp_path), "--json"]).stdout)
        assert audit_json["schema_version"] == SCHEMA_VERSION

        docker_json = json.loads(runner.invoke(app, ["docker", "scan", "--json"]).stdout)
        assert docker_json["schema_version"] == SCHEMA_VERSION

        global_json = json.loads(runner.invoke(app, ["global", "scan", "--json"]).stdout)
        assert global_json["schema_version"] == SCHEMA_VERSION


# ---- 8. Extended Coverage: Edge Cases, Interactive Flows, Universal TUI Execution ----


def test_ollama_cli_edge_cases() -> None:
    """Verify Ollama list empty, clean dry-run, missing model, cancel, and error handling."""
    model = OllamaModel("mistral:7b", "111222", 4_000_000_000, "1 week ago")

    with (
        patch("devsweep.cli.check_ollama_available", return_value=(True, None)),
        patch("devsweep.cli.list_ollama_models", return_value=[]),
    ):
        res_empty = runner.invoke(app, ["global", "ollama", "list", "--no-color"])
        assert res_empty.exit_code == 0
        assert "No local Ollama models" in res_empty.stdout

        res_clean_empty = runner.invoke(app, ["global", "ollama", "clean", "--no-color"])
        assert res_clean_empty.exit_code == 0

    with (
        patch("devsweep.cli.check_ollama_available", return_value=(True, None)),
        patch("devsweep.cli.list_ollama_models", return_value=[model]),
    ):
        res_table = runner.invoke(app, ["global", "ollama", "list", "--no-color"])
        assert res_table.exit_code == 0
        assert "mistral:7b" in res_table.stdout

        res_dry = runner.invoke(app, ["global", "ollama", "clean", "--dry-run", "--no-color"])
        assert res_dry.exit_code == 0
        assert "DRY RUN" in res_dry.stdout

        res_missing = runner.invoke(app, ["global", "ollama", "clean", "nope:latest", "--yes"])
        assert res_missing.exit_code == 1

        res_cancel = runner.invoke(
            app, ["global", "ollama", "clean", "--no-color"], input="n\n"
        )
        assert res_cancel.exit_code == 0
        assert "cancelled" in res_cancel.stdout.lower()

    with (
        patch("devsweep.cli.check_ollama_available", return_value=(True, None)),
        patch("devsweep.cli.list_ollama_models", return_value=[model]),
        patch(
            "devsweep.cli.remove_ollama_models",
            return_value=([], [("mistral:7b", "busy")], 0),
        ),
        patch("devsweep.cli.record_sweep"),
    ):
        res_fail = runner.invoke(app, ["global", "ollama", "clean", "--yes", "--no-color"])
        assert res_fail.exit_code == 1
        assert "Failed" in res_fail.stdout


def test_ollama_remove_dry_run_and_failure() -> None:
    """Verify remove_ollama_models handles dry_run and non-zero exit codes safely."""
    model = OllamaModel("phi3:mini", "999", 2_000_000, "1d ago")
    removed, failed, reclaimed = remove_ollama_models([model], dry_run=True)
    assert removed == []
    assert failed == []
    assert reclaimed == 0

    mock_fail = MagicMock(returncode=1, stdout="", stderr="model in use")
    with patch("devsweep.caches.subprocess.run", return_value=mock_fail):
        removed2, failed2, reclaimed2 = remove_ollama_models([model], dry_run=False)
        assert removed2 == []
        assert len(failed2) == 1
        assert "model in use" in failed2[0][1]
        assert reclaimed2 == 0


def test_huggingface_cli_clean_interactive_dry_run_and_cancel(tmp_path: Path) -> None:
    """Verify `devsweep global hf` table, dry-run, interactive selection, cancel, and clean."""
    hub = tmp_path / "hub"
    repo_dir = hub / "models--openai--whisper-tiny"
    _make_file(repo_dir / "model.bin", 512)
    repos = scan_huggingface_repos(hub_dir=hub)
    assert len(repos) == 1

    with patch("devsweep.cli.scan_huggingface_repos", return_value=[]):
        assert runner.invoke(app, ["global", "hf", "scan", "--no-color"]).exit_code == 0
        assert runner.invoke(app, ["global", "hf", "clean", "--no-color"]).exit_code == 0

    with patch("devsweep.cli.scan_huggingface_repos", return_value=repos):
        res_tbl = runner.invoke(app, ["global", "hf", "scan", "--no-color"])
        assert res_tbl.exit_code == 0
        assert "openai/whisper-tiny" in res_tbl.stdout

        res_dry = runner.invoke(app, ["global", "hf", "clean", "--dry-run", "--no-color"])
        assert res_dry.exit_code == 0
        assert "DRY RUN" in res_dry.stdout

        res_cancel = runner.invoke(app, ["global", "hf", "clean", "--no-color"], input="n\n")
        assert res_cancel.exit_code == 0
        assert "cancelled" in res_cancel.stdout.lower()

        res_inter_empty = runner.invoke(
            app, ["global", "hf", "clean", "-i", "--no-color"], input="q\n"
        )
        assert res_inter_empty.exit_code == 0

    with (
        patch("devsweep.cli.scan_huggingface_repos", return_value=repos),
        patch("devsweep.cli.record_sweep"),
    ):
        res_clean = runner.invoke(app, ["global", "hf", "clean", "--yes", "--no-color"])
        assert res_clean.exit_code == 0
        assert not repo_dir.exists()


def test_universal_tui_filter_navigation_and_cancel(tmp_path: Path) -> None:
    """Verify UniversalTuiState filter (/), ESC, none (n), UP/DOWN, and quit (q)."""
    now = datetime.now(tz=timezone.utc)
    items = [
        ScanResult(tmp_path / "alpha" / "node_modules", 1000, FolderType.NODE_MODULES, now),
        ScanResult(tmp_path / "beta" / ".venv", 2000, FolderType.VENV, now),
    ]
    uni = UniversalTuiState(
        project_items=items,
        global_items=[],
        docker_items=[],
        ollama_items=[],
        base_path=tmp_path,
    )
    uni.handle_key("DOWN")
    assert uni.cursors[0] == 1
    uni.handle_key("UP")
    assert uni.cursors[0] == 0
    uni.handle_key("a")
    assert uni.total_selected_count == 2
    uni.handle_key("n")
    assert uni.total_selected_count == 0

    # Live filter
    uni.handle_key("/")
    uni.handle_key("b")
    uni.handle_key("e")
    uni.handle_key("ENTER")
    assert uni.filter_query == "be"
    assert len(uni._current_rows()) == 1
    uni.handle_key("ESC")
    assert uni.filter_query == ""
    assert uni.handle_key("q") is False
    assert uni.cancelled is True


@pytest.mark.bare_names
def test_tui_all_executes_all_four_categories(tmp_path: Path) -> None:
    """Verify `devsweep tui --all` executes confirmed cleanups across all 4 tabs."""
    nm = tmp_path / "app" / "node_modules"
    _make_file(nm / "pkg.js", 512)
    now = datetime.now(tz=timezone.utc)
    proj = [ScanResult(nm, 512, FolderType.NODE_MODULES, now)]
    glob = [
        GlobalCacheItem("pip", "pip", CacheCategory.PACKAGE_MANAGER, tmp_path / "pip", 256, "d")
    ]
    dock = [DockerResource("c1", "old_container", DockerResourceType.CONTAINER, 128, "Exited")]
    olla = [OllamaModel("tiny:1b", "abc", 64, "1d ago")]

    from devsweep.models import DockerCleanResult, GlobalCleanResult

    with (
        patch("devsweep.cli.scan_global_caches", return_value=glob),
        patch("devsweep.cli.check_docker_available", return_value=(True, None)),
        patch("devsweep.cli.scan_docker_resources", return_value=dock),
        patch("devsweep.cli.check_ollama_available", return_value=(True, None)),
        patch("devsweep.cli.list_ollama_models", return_value=olla),
        patch("devsweep.cli.run_universal_tui", return_value=(proj, glob, dock, olla, False)),
        patch("devsweep.cli.confirm_deletion", return_value=True),
        patch("devsweep.cli.confirm_global_clean", return_value=True),
        patch("devsweep.cli.confirm_docker_deletion", return_value=True),
        patch("devsweep.cli.confirm_ollama_removal", return_value=True),
        patch(
            "devsweep.cli.clean_global_caches",
            return_value=GlobalCleanResult(cleaned=["pip"], reclaimed_bytes=256),
        ),
        patch(
            "devsweep.cli.clean_docker_resources",
            return_value=DockerCleanResult(cleaned=["old_container"], reclaimed_bytes=128),
        ),
        patch("devsweep.cli.remove_ollama_models", return_value=(olla, [], 64)),
        patch("devsweep.cli_common.record_sweep") as project_rec,
        patch("devsweep.cli.record_sweep") as mock_rec,
    ):
        res = runner.invoke(app, ["tui", str(tmp_path), "--all", "--no-color"])
        assert res.exit_code == 0
        assert not nm.exists()
        assert project_rec.call_count == 1
        assert mock_rec.call_count == 3


def test_doctor_detects_valid_and_invalid_config(tmp_path: Path) -> None:
    """Verify run_doctor_checks reports ok for valid config and warn for invalid config."""
    cfg_file = tmp_path / "devsweep.toml"
    cfg_file.write_text("[clean]\ntrash = true\n", encoding="utf-8")
    with (
        patch("devsweep.doctor.check_docker_available", return_value=(True, None)),
        patch("devsweep.doctor.check_ollama_available", return_value=(True, None)),
    ):
        checks_ok = run_doctor_checks(cwd=tmp_path)
        cfg_chk = next(c for c in checks_ok if c.name == "Configuration")
        assert cfg_chk.status == "ok"

    cfg_file.write_text("[clean]\ntrash = 'broken'\n", encoding="utf-8")
    with (
        patch("devsweep.doctor.check_docker_available", return_value=(False, "off")),
        patch("devsweep.doctor.check_ollama_available", return_value=(False, "off")),
    ):
        checks_bad = run_doctor_checks(cwd=tmp_path)
        cfg_chk_bad = next(c for c in checks_bad if c.name == "Configuration")
        assert cfg_chk_bad.status == "warn"


def test_cli_quiet_flag_and_invalid_format_and_check_errors(tmp_path: Path) -> None:
    """Verify --quiet flag, invalid --format handling, and invalid --warn-above handling."""
    _make_file(tmp_path / "app" / "node_modules" / "a.js", 128)

    res_q = runner.invoke(app, ["-q", "scan", str(tmp_path), "--no-color"])
    assert res_q.exit_code == 0

    res_bad_fmt = runner.invoke(app, ["scan", str(tmp_path), "--format", "yaml"])
    assert res_bad_fmt.exit_code == 1

    res_bad_warn = runner.invoke(app, ["check", str(tmp_path), "--warn-above", "not_a_size"])
    assert res_bad_warn.exit_code == 1

    res_bad_protect = runner.invoke(app, ["scan", str(tmp_path), "--protect-recent", "invalid"])
    assert res_bad_protect.exit_code == 1


@pytest.mark.parametrize("target", VALID_SCHEMA_TARGETS)
def test_schema_cli_each_target_valid_json(target: str) -> None:
    """Verify `devsweep schema --target <target>` outputs valid Draft 2020-12 schema."""
    res = runner.invoke(app, ["schema", "--target", target])
    assert res.exit_code == 0
    doc = json.loads(res.stdout)
    assert doc["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert "properties" in doc


@pytest.mark.parametrize(
    ("alias", "expected"),
    [
        ("nx", FolderType.NX),
        ("docusaurus", FolderType.DOCUSAURUS),
        ("storybook", FolderType.STORYBOOK),
        ("playwright", FolderType.PLAYWRIGHT_REPORT),
        ("test-results", FolderType.TEST_RESULTS),
        ("zig", FolderType.ZIG_CACHE),
        ("zig-out", FolderType.ZIG_OUT),
        ("elixir", FolderType.ELIXIR_BUILD),
        ("deps", FolderType.ELIXIR_DEPS),
        ("stack", FolderType.HASKELL_STACK),
        ("cabal", FolderType.HASKELL_DIST),
        ("cmake", FolderType.CMAKE_BUILD),
        ("pods", FolderType.PODS),
        ("godot", FolderType.GODOT),
        ("cdk", FolderType.CDK_OUT),
        ("sam", FolderType.AWS_SAM),
        ("serverless", FolderType.SERVERLESS),
    ],
)
def test_parse_folder_types_v1_aliases(alias: str, expected: FolderType) -> None:
    """Verify all new v1.0 stack CLI aliases resolve to their FolderType."""
    from devsweep.scanner import parse_folder_types

    parsed = parse_folder_types([alias])
    assert parsed is not None
    assert expected in parsed


@pytest.mark.parametrize(
    ("raw_fmt", "expected_fmt"),
    [
        (None, "table"),
        ("table", "table"),
        ("json", "json"),
        ("md", "md"),
        ("markdown", "md"),
        ("csv", "csv"),
    ],
)
def test_normalize_export_format_matrix(raw_fmt: str | None, expected_fmt: str) -> None:
    """Verify export format normalization across all supported values."""
    assert normalize_export_format(raw_fmt) == expected_fmt
