"""Cross-platform discovery and safe cleanup for 30+ global developer, AI/ML, Ollama & HF caches."""

import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from devsweep.cleaner import move_to_trash
from devsweep.models import (
    CacheCategory,
    GlobalCacheItem,
    GlobalCleanResult,
    HuggingFaceRepoItem,
    OllamaModel,
)
from devsweep.scanner import calculate_dir_size
from devsweep.utils import is_path_junction, parse_size, safe_rmtree

SUPPORTED_CACHE_CATEGORIES: tuple[CacheCategory, ...] = (
    CacheCategory.AI_ML,
    CacheCategory.PACKAGE_MANAGER,
    CacheCategory.BROWSER,
    CacheCategory.IDE_MOBILE,
)

_CACHE_CATEGORY_ALIASES: dict[str, CacheCategory] = {
    "ai_ml": CacheCategory.AI_ML,
    "ai": CacheCategory.AI_ML,
    "ml": CacheCategory.AI_ML,
    "llm": CacheCategory.AI_ML,
    "package_manager": CacheCategory.PACKAGE_MANAGER,
    "packages": CacheCategory.PACKAGE_MANAGER,
    "pkg": CacheCategory.PACKAGE_MANAGER,
    "browser": CacheCategory.BROWSER,
    "browsers": CacheCategory.BROWSER,
    "ide_mobile": CacheCategory.IDE_MOBILE,
    "ide": CacheCategory.IDE_MOBILE,
    "mobile": CacheCategory.IDE_MOBILE,
}

_OLLAMA_COL_SPLIT_RE = re.compile(r"\s{2,}")


def parse_cache_categories(raw_categories: Sequence[str] | None) -> set[CacheCategory] | None:
    """Parse CLI `--category` values into a set of CacheCategory."""
    if not raw_categories:
        return None

    parsed: set[CacheCategory] = set()
    invalid: list[str] = []
    for raw_item in raw_categories:
        for token in raw_item.split(","):
            cleaned = token.strip()
            if not cleaned:
                continue
            matched = _CACHE_CATEGORY_ALIASES.get(cleaned.lower())
            if matched is None:
                invalid.append(cleaned)
            else:
                parsed.add(matched)

    if invalid:
        supported = ", ".join(c.value for c in SUPPORTED_CACHE_CATEGORIES)
        raise ValueError(
            f"Unknown cache category(s): {', '.join(invalid)}. Supported: {supported}"
        )

    return parsed or None


@dataclass(frozen=True, slots=True)
class _CacheSpec:
    cache_id: str
    name: str
    category: CacheCategory
    candidates: tuple[Path, ...]
    description: str
    native_clean_cmd: tuple[str, ...] | None = None
    safe_direct_delete: bool = True
    warning: str | None = None


def _get_hf_hub_candidates(home: Path) -> tuple[Path, ...]:
    hf_home = os.environ.get("HF_HOME")
    hf_hub = os.environ.get("HF_HUB_CACHE")
    hf_candidates: list[Path] = []
    if hf_hub:
        hf_candidates.append(Path(hf_hub).expanduser())
    if hf_home:
        hf_candidates.append(Path(hf_home).expanduser() / "hub")
    hf_candidates.append(home / ".cache" / "huggingface" / "hub")
    return tuple(hf_candidates)


def _get_cache_specs(home: Path, platform: str) -> list[_CacheSpec]:
    """Return 30+ known developer, IDE, browser, and AI/ML cache locations for the host OS."""
    is_win = platform == "win32"
    is_mac = platform == "darwin"

    local_app = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
    roaming_app = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
    xdg_cache = Path(os.environ.get("XDG_CACHE_HOME", str(home / ".cache")))
    xdg_data = Path(os.environ.get("XDG_DATA_HOME", str(home / ".local" / "share")))
    xdg_config = Path(os.environ.get("XDG_CONFIG_HOME", str(home / ".config")))
    mac_caches = home / "Library" / "Caches"
    mac_support = home / "Library" / "Application Support"

    torch_home = os.environ.get("TORCH_HOME")
    torch_candidates = [
        *([] if not torch_home else [Path(torch_home).expanduser()]),
        xdg_cache / "torch",
    ]

    ollama_env = os.environ.get("OLLAMA_MODELS")
    ollama_candidates = [
        *([] if not ollama_env else [Path(ollama_env).expanduser()]),
        home / ".ollama" / "models",
    ]

    uv_env = os.environ.get("UV_CACHE_DIR")
    uv_candidates = [
        *([] if not uv_env else [Path(uv_env).expanduser()]),
        local_app / "uv" / "cache" if is_win else (mac_caches / "uv" if is_mac else xdg_cache / "uv"),
    ]

    playwright_env = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    playwright_candidates = [
        *([] if not playwright_env else [Path(playwright_env).expanduser()]),
        (
            local_app / "ms-playwright"
            if is_win
            else (mac_caches / "ms-playwright" if is_mac else xdg_cache / "ms-playwright")
        ),
    ]

    vscode_base = (
        roaming_app / "Code"
        if is_win
        else (mac_support / "Code" if is_mac else xdg_config / "Code")
    )
    cursor_base = (
        roaming_app / "Cursor"
        if is_win
        else (mac_support / "Cursor" if is_mac else xdg_config / "Cursor")
    )

    specs: list[_CacheSpec] = [
        # --- AI / ML Caches ---
        _CacheSpec(
            cache_id="huggingface",
            name="HuggingFace Hub Cache",
            category=CacheCategory.AI_ML,
            candidates=_get_hf_hub_candidates(home),
            description="Downloaded HuggingFace model weights and datasets (`devsweep global hf` for per-model)",
            warning="Re-downloading large models may take time.",
        ),
        _CacheSpec(
            cache_id="ollama",
            name="Ollama Local Models",
            category=CacheCategory.AI_ML,
            candidates=tuple(ollama_candidates),
            description="Local LLM weights (manage per-model safely via `devsweep global ollama`)",
            safe_direct_delete=False,
            warning="Never delete blobs manually; use `devsweep global ollama clean` or `ollama rm <model>`.",
        ),
        _CacheSpec(
            cache_id="torch",
            name="PyTorch / TorchHub Cache",
            category=CacheCategory.AI_ML,
            candidates=tuple(torch_candidates),
            description="Cached PyTorch pretrained weights and hub checkpoints",
        ),
        _CacheSpec(
            cache_id="whisper",
            name="Whisper Model Cache",
            category=CacheCategory.AI_ML,
            candidates=(xdg_cache / "whisper",),
            description="Cached OpenAI Whisper speech model checkpoints",
        ),
        # --- Browser & E2E Caches ---
        _CacheSpec(
            cache_id="playwright",
            name="Playwright Browsers",
            category=CacheCategory.BROWSER,
            candidates=tuple(playwright_candidates),
            description="Downloaded Chromium/Firefox/WebKit binaries for Playwright",
        ),
        _CacheSpec(
            cache_id="puppeteer",
            name="Puppeteer Browsers",
            category=CacheCategory.BROWSER,
            candidates=(xdg_cache / "puppeteer",),
            description="Downloaded Chrome binaries for Puppeteer",
        ),
        _CacheSpec(
            cache_id="cypress",
            name="Cypress Binary Cache",
            category=CacheCategory.BROWSER,
            candidates=(
                local_app / "Cypress" / "Cache"
                if is_win
                else (mac_caches / "Cypress" if is_mac else xdg_cache / "Cypress"),
            ),
            description="Cached Cypress test runner binaries",
        ),
        # --- Global Package Manager Caches ---
        _CacheSpec(
            cache_id="pip",
            name="pip Wheel Cache",
            category=CacheCategory.PACKAGE_MANAGER,
            candidates=(
                local_app / "pip" / "Cache"
                if is_win
                else (mac_caches / "pip" if is_mac else xdg_cache / "pip"),
            ),
            description="Cached Python wheels and HTTP downloads",
            native_clean_cmd=("pip", "cache", "purge"),
        ),
        _CacheSpec(
            cache_id="uv",
            name="uv Cache",
            category=CacheCategory.PACKAGE_MANAGER,
            candidates=tuple(uv_candidates),
            description="Global uv wheel and build metadata cache",
            native_clean_cmd=("uv", "cache", "clean"),
        ),
        _CacheSpec(
            cache_id="poetry",
            name="Poetry Cache",
            category=CacheCategory.PACKAGE_MANAGER,
            candidates=(
                local_app / "pypoetry" / "Cache"
                if is_win
                else (mac_caches / "pypoetry" if is_mac else xdg_cache / "pypoetry"),
            ),
            description="Poetry package & artifact cache",
            native_clean_cmd=("poetry", "cache", "clear", ".", "--all", "-n"),
        ),
        _CacheSpec(
            cache_id="conda",
            name="Conda Package Cache",
            category=CacheCategory.PACKAGE_MANAGER,
            candidates=(home / "miniconda3" / "pkgs", home / "anaconda3" / "pkgs", home / ".conda" / "pkgs"),
            description="Conda downloaded package tarballs (`conda clean --all`)",
            native_clean_cmd=("conda", "clean", "--all", "--yes"),
            safe_direct_delete=False,
            warning="Managed safely via `conda clean --all --yes` to avoid breaking hardlinked envs.",
        ),
        _CacheSpec(
            cache_id="pipenv",
            name="Pipenv Cache",
            category=CacheCategory.PACKAGE_MANAGER,
            candidates=(
                local_app / "pipenv" / "pipenv" / "Cache"
                if is_win
                else (mac_caches / "pipenv" if is_mac else xdg_cache / "pipenv"),
            ),
            description="Pipenv dependency resolution & wheel cache",
        ),
        _CacheSpec(
            cache_id="npm",
            name="npm Cache",
            category=CacheCategory.PACKAGE_MANAGER,
            candidates=(local_app / "npm-cache" if is_win else home / ".npm",),
            description="Global npm package tarball cache",
            native_clean_cmd=("npm", "cache", "clean", "--force"),
        ),
        _CacheSpec(
            cache_id="pnpm",
            name="pnpm Content Store",
            category=CacheCategory.PACKAGE_MANAGER,
            candidates=(
                local_app / "pnpm" / "store"
                if is_win
                else (home / "Library" / "pnpm" / "store" if is_mac else xdg_data / "pnpm" / "store"),
            ),
            description="Global pnpm store (pruned safely via `pnpm store prune`)",
            native_clean_cmd=("pnpm", "store", "prune"),
            safe_direct_delete=False,
            warning="Active projects hardlink to pnpm store; only pruned via `pnpm store prune`.",
        ),
        _CacheSpec(
            cache_id="yarn",
            name="Yarn Cache",
            category=CacheCategory.PACKAGE_MANAGER,
            candidates=(
                local_app / "Yarn" / "Cache"
                if is_win
                else (mac_caches / "Yarn" if is_mac else xdg_cache / "yarn"),
            ),
            description="Global Yarn package cache",
        ),
        _CacheSpec(
            cache_id="bun",
            name="Bun Install Cache",
            category=CacheCategory.PACKAGE_MANAGER,
            candidates=(home / ".bun" / "install" / "cache",),
            description="Global Bun package cache",
        ),
        _CacheSpec(
            cache_id="cargo",
            name="Cargo Registry Cache",
            category=CacheCategory.PACKAGE_MANAGER,
            candidates=(home / ".cargo" / "registry" / "cache",),
            description="Downloaded Rust crate archives (.crate)",
        ),
        _CacheSpec(
            cache_id="go_build",
            name="Go Build Cache",
            category=CacheCategory.PACKAGE_MANAGER,
            candidates=(
                local_app / "go-build"
                if is_win
                else (mac_caches / "go-build" if is_mac else xdg_cache / "go-build"),
            ),
            description="Compiled Go build artifacts cache",
            native_clean_cmd=("go", "clean", "-cache"),
        ),
        _CacheSpec(
            cache_id="gradle",
            name="Gradle Global Caches",
            category=CacheCategory.PACKAGE_MANAGER,
            candidates=(home / ".gradle" / "caches",),
            description="Gradle downloaded artifacts and build transform caches",
        ),
        _CacheSpec(
            cache_id="nuget",
            name="NuGet Global Packages",
            category=CacheCategory.PACKAGE_MANAGER,
            candidates=(home / ".nuget" / "packages",),
            description="Global .NET NuGet package cache",
        ),
        _CacheSpec(
            cache_id="composer",
            name="Composer PHP Cache",
            category=CacheCategory.PACKAGE_MANAGER,
            candidates=(
                local_app / "Composer"
                if is_win
                else (mac_caches / "composer" if is_mac else xdg_cache / "composer"),
            ),
            description="Global PHP Composer archive cache",
            native_clean_cmd=("composer", "clear-cache"),
        ),
        _CacheSpec(
            cache_id="dart_pub",
            name="Dart / Flutter Pub Cache",
            category=CacheCategory.PACKAGE_MANAGER,
            candidates=(local_app / "Pub" / "Cache" if is_win else home / ".pub-cache",),
            description="Global Dart & Flutter package cache",
            native_clean_cmd=("dart", "pub", "cache", "clean", "--force"),
        ),
        _CacheSpec(
            cache_id="zig",
            name="Zig Global Cache",
            category=CacheCategory.PACKAGE_MANAGER,
            candidates=(
                local_app / "zig"
                if is_win
                else (mac_caches / "zig" if is_mac else xdg_cache / "zig"),
            ),
            description="Global Zig build & package cache",
        ),
        _CacheSpec(
            cache_id="pre_commit",
            name="pre-commit Hook Environments",
            category=CacheCategory.PACKAGE_MANAGER,
            candidates=(xdg_cache / "pre-commit",),
            description="Cached pre-commit hook virtualenvs",
            native_clean_cmd=("pre-commit", "clean"),
        ),
        # --- IDE & Mobile Caches (Safe Transient Caches Only) ---
        _CacheSpec(
            cache_id="android_build_cache",
            name="Android Build Cache",
            category=CacheCategory.IDE_MOBILE,
            candidates=(home / ".android" / "build-cache",),
            description="Android SDK/Gradle shared build cache",
        ),
        _CacheSpec(
            cache_id="vscode_cache",
            name="VS Code CachedData",
            category=CacheCategory.IDE_MOBILE,
            candidates=(vscode_base / "CachedData", vscode_base / "Cache"),
            description="VS Code transient bytecode & HTTP caches (never touches settings/extensions)",
        ),
        _CacheSpec(
            cache_id="cursor_cache",
            name="Cursor CachedData",
            category=CacheCategory.IDE_MOBILE,
            candidates=(cursor_base / "CachedData", cursor_base / "Cache"),
            description="Cursor IDE transient caches (never touches settings/extensions)",
        ),
        _CacheSpec(
            cache_id="jetbrains_cache",
            name="JetBrains IDE Caches",
            category=CacheCategory.IDE_MOBILE,
            candidates=(
                local_app / "JetBrains"
                if is_win
                else (mac_caches / "JetBrains" if is_mac else xdg_cache / "JetBrains"),
            ),
            description="JetBrains IDE index caches (rebuilt automatically on IDE launch)",
            warning="Close running JetBrains IDEs before clearing.",
        ),
    ]

    if is_mac:
        specs.extend(
            [
                _CacheSpec(
                    cache_id="xcode_derived_data",
                    name="Xcode DerivedData",
                    category=CacheCategory.IDE_MOBILE,
                    candidates=(home / "Library" / "Developer" / "Xcode" / "DerivedData",),
                    description="Xcode intermediate build products and indexes",
                ),
                _CacheSpec(
                    cache_id="cocoapods",
                    name="CocoaPods Cache",
                    category=CacheCategory.PACKAGE_MANAGER,
                    candidates=(mac_caches / "CocoaPods",),
                    description="Downloaded CocoaPods specs and archives",
                ),
                _CacheSpec(
                    cache_id="swiftpm",
                    name="SwiftPM Cache",
                    category=CacheCategory.PACKAGE_MANAGER,
                    candidates=(mac_caches / "org.swift.swiftpm",),
                    description="Swift Package Manager repository cache",
                ),
            ]
        )

    return specs


def _measure_spec(spec: _CacheSpec) -> GlobalCacheItem | None:
    """Locate the first existing directory for a cache spec and measure its size."""
    for candidate in spec.candidates:
        try:
            if not candidate.exists() or not candidate.is_dir():
                continue
            if candidate.is_symlink() or is_path_junction(candidate):
                continue
            size = calculate_dir_size(candidate)
            if size <= 0:
                continue
            return GlobalCacheItem(
                cache_id=spec.cache_id,
                name=spec.name,
                category=spec.category,
                path=candidate,
                size_bytes=size,
                description=spec.description,
                native_clean_cmd=spec.native_clean_cmd,
                safe_direct_delete=spec.safe_direct_delete,
                warning=spec.warning,
            )
        except OSError:
            continue
    return None


def scan_global_caches(
    *,
    categories: set[CacheCategory] | None = None,
    home_dir: Path | None = None,
    platform: str | None = None,
) -> list[GlobalCacheItem]:
    """Discover existing global developer, browser, IDE, and AI/ML caches with sizes."""
    home = (home_dir or Path.home()).expanduser().resolve()
    active_platform = platform or sys.platform
    specs = _get_cache_specs(home, active_platform)
    if categories is not None:
        specs = [s for s in specs if s.category in categories]

    if not specs:
        return []

    max_workers = min(8, len(specs), (os.cpu_count() or 2) * 2)
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        found = [item for item in pool.map(_measure_spec, specs) if item is not None]

    found.sort(key=lambda item: (-item.size_bytes, item.category.value, item.name))
    return found


def clean_global_caches(
    items: Sequence[GlobalCacheItem],
    *,
    dry_run: bool = False,
    use_trash: bool = False,
    on_progress: Callable[[GlobalCacheItem, int, int], None] | None = None,
) -> GlobalCleanResult:
    """Safely clean selected global caches using native commands when available."""
    result = GlobalCleanResult(used_trash=use_trash)
    total = len(items)

    for index, item in enumerate(items, start=1):
        if on_progress is not None:
            on_progress(item, index, total)

        if dry_run:
            result.skipped.append((item.name, "Dry run - no caches removed"))
            continue

        if item.native_clean_cmd is not None and not use_trash:
            binary = item.native_clean_cmd[0]
            if shutil.which(binary) is not None:
                try:
                    completed = subprocess.run(
                        list(item.native_clean_cmd),
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=120,
                    )
                    if completed.returncode == 0:
                        after = calculate_dir_size(item.path) if item.path.exists() else 0
                        reclaimed = max(0, item.size_bytes - after)
                        result.cleaned.append(item)
                        result.reclaimed_bytes += reclaimed or item.size_bytes
                        continue
                    err = (completed.stderr or completed.stdout).strip() or "Command failed"
                    if not item.safe_direct_delete:
                        result.failed.append((item.name, err))
                        continue
                except (subprocess.TimeoutExpired, OSError) as exc:
                    if not item.safe_direct_delete:
                        result.failed.append((item.name, str(exc)))
                        continue

        if not item.safe_direct_delete:
            reason = item.warning or "Requires tool-native command; direct deletion blocked for safety."
            result.skipped.append((item.name, reason))
            continue

        try:
            if item.path.is_symlink() or is_path_junction(item.path):
                result.skipped.append((item.name, "Refusing to delete symlink or junction."))
                continue
            if use_trash:
                move_to_trash(item.path)
            else:
                safe_rmtree(item.path)
        except (PermissionError, OSError, RuntimeError) as exc:
            result.failed.append((item.name, str(exc)))
            continue

        result.cleaned.append(item)
        result.reclaimed_bytes += item.size_bytes

    return result


# ---- Granular Ollama Model Inspection & Safe Removal (Issue #19) ----


def check_ollama_available(timeout: int = 5) -> tuple[bool, str | None]:
    """Check whether the Ollama CLI is installed and reachable."""
    if shutil.which("ollama") is None:
        return False, "Ollama CLI is not installed or not available in PATH."
    try:
        completed = subprocess.run(
            ["ollama", "list"],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False, "Timed out while contacting Ollama."
    except OSError as exc:
        return False, f"Unable to execute Ollama CLI: {exc}"

    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        return False, f"Ollama server is unreachable: {detail}" if detail else "Ollama is unreachable."
    return True, None


def parse_ollama_list_output(stdout: str) -> list[OllamaModel]:
    """Parse tabular output from `ollama list` into typed OllamaModel items."""
    models: list[OllamaModel] = []
    for idx, line in enumerate(stdout.splitlines()):
        stripped = line.strip()
        if not stripped:
            continue
        if idx == 0 and stripped.upper().startswith("NAME"):
            continue
        cols = _OLLAMA_COL_SPLIT_RE.split(stripped)
        if len(cols) < 3:
            continue
        name = cols[0].strip()
        model_id = cols[1].strip()
        raw_size = cols[2].strip()
        modified = cols[3].strip() if len(cols) >= 4 else ""
        try:
            size_bytes = parse_size(raw_size)
        except ValueError:
            size_bytes = 0
        models.append(
            OllamaModel(
                name=name,
                model_id=model_id,
                size_bytes=size_bytes,
                modified=modified,
            )
        )
    models.sort(key=lambda m: (-m.size_bytes, m.name))
    return models


def list_ollama_models(timeout: int = 10) -> list[OllamaModel]:
    """Return all local Ollama models reported by `ollama list`."""
    if shutil.which("ollama") is None:
        return []
    try:
        completed = subprocess.run(
            ["ollama", "list"],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except (subprocess.TimeoutExpired, OSError):
        return []
    if completed.returncode != 0:
        return []
    return parse_ollama_list_output(completed.stdout)


def remove_ollama_models(
    models: Sequence[OllamaModel],
    *,
    dry_run: bool = False,
) -> tuple[list[OllamaModel], list[tuple[str, str]], int]:
    """Safely remove selected Ollama models via `ollama rm <model>` (never raw blob deletion)."""
    removed: list[OllamaModel] = []
    failed: list[tuple[str, str]] = []
    reclaimed = 0

    for model in models:
        if dry_run:
            continue
        try:
            completed = subprocess.run(
                ["ollama", "rm", model.name],
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            failed.append((model.name, str(exc)))
            continue

        if completed.returncode != 0:
            err = (completed.stderr or completed.stdout).strip() or "ollama rm failed"
            failed.append((model.name, err))
            continue

        removed.append(model)
        reclaimed += model.size_bytes

    return removed, failed, reclaimed


# ---- Granular HuggingFace Hub Per-Repo Inspection & Removal ----


def _parse_hf_dir_name(dir_name: str) -> tuple[str, str] | None:
    """Parse `models--org--repo` / `datasets--org--repo` / `spaces--org--repo`."""
    for prefix, repo_type in (
        ("models--", "model"),
        ("datasets--", "dataset"),
        ("spaces--", "space"),
    ):
        if dir_name.startswith(prefix):
            raw_id = dir_name[len(prefix) :].replace("--", "/")
            if raw_id:
                return repo_type, raw_id
    return None


def scan_huggingface_repos(
    *,
    hub_dir: Path | None = None,
    home_dir: Path | None = None,
) -> list[HuggingFaceRepoItem]:
    """List individual cached HuggingFace Hub models, datasets, and spaces with sizes."""
    home = (home_dir or Path.home()).expanduser().resolve()
    candidates = [hub_dir] if hub_dir is not None else list(_get_hf_hub_candidates(home))

    active_hub: Path | None = None
    for cand in candidates:
        if cand is not None and cand.exists() and cand.is_dir():
            active_hub = cand
            break
    if active_hub is None:
        return []

    repos: list[HuggingFaceRepoItem] = []
    try:
        with os.scandir(active_hub) as entries:
            for entry in entries:
                if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                    continue
                parsed = _parse_hf_dir_name(entry.name)
                if parsed is None:
                    continue
                repo_type, repo_id = parsed
                entry_path = Path(entry.path)
                if is_path_junction(entry_path):
                    continue
                size = calculate_dir_size(entry_path)
                mtime = datetime.fromtimestamp(
                    entry.stat(follow_symlinks=False).st_mtime, tz=timezone.utc
                )
                repos.append(
                    HuggingFaceRepoItem(
                        repo_id=repo_id,
                        repo_type=repo_type,
                        path=entry_path,
                        size_bytes=size,
                        modified_time=mtime,
                    )
                )
    except OSError:
        return []

    repos.sort(key=lambda r: (-r.size_bytes, r.repo_id))
    return repos


def clean_huggingface_repos(
    repos: Sequence[HuggingFaceRepoItem],
    *,
    dry_run: bool = False,
    use_trash: bool = False,
) -> tuple[list[HuggingFaceRepoItem], list[tuple[str, str]], int]:
    """Safely remove or move selected HuggingFace cached repositories to Trash."""
    cleaned: list[HuggingFaceRepoItem] = []
    failed: list[tuple[str, str]] = []
    reclaimed = 0

    for repo in repos:
        if dry_run:
            continue
        try:
            if repo.path.is_symlink() or is_path_junction(repo.path):
                failed.append((repo.repo_id, "Refusing to delete symlink or junction."))
                continue
            if use_trash:
                move_to_trash(repo.path)
            else:
                safe_rmtree(repo.path)
        except (PermissionError, OSError, RuntimeError) as exc:
            failed.append((repo.repo_id, str(exc)))
            continue
        cleaned.append(repo)
        reclaimed += repo.size_bytes

    return cleaned, failed, reclaimed
