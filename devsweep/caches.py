"""Cross-platform discovery and safe cleanup for global developer and AI/ML caches."""

import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from devsweep.cleaner import move_to_trash
from devsweep.models import CacheCategory, GlobalCacheItem, GlobalCleanResult
from devsweep.scanner import calculate_dir_size
from devsweep.utils import is_path_junction, safe_rmtree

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


def _get_cache_specs(home: Path, platform: str) -> list[_CacheSpec]:
    """Return known developer & AI/ML cache locations for the host OS."""
    is_win = platform == "win32"
    is_mac = platform == "darwin"

    local_app = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
    xdg_cache = Path(os.environ.get("XDG_CACHE_HOME", str(home / ".cache")))
    xdg_data = Path(os.environ.get("XDG_DATA_HOME", str(home / ".local" / "share")))
    mac_caches = home / "Library" / "Caches"

    hf_home = os.environ.get("HF_HOME")
    hf_hub = os.environ.get("HF_HUB_CACHE")
    hf_candidates: list[Path] = []
    if hf_hub:
        hf_candidates.append(Path(hf_hub).expanduser())
    if hf_home:
        hf_candidates.append(Path(hf_home).expanduser() / "hub")
    hf_candidates.append(home / ".cache" / "huggingface" / "hub")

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

    specs: list[_CacheSpec] = [
        # --- AI / ML Caches ---
        _CacheSpec(
            cache_id="huggingface",
            name="HuggingFace Hub Cache",
            category=CacheCategory.AI_ML,
            candidates=tuple(hf_candidates),
            description="Downloaded HuggingFace model weights and datasets",
            warning="Re-downloading large models may take time.",
        ),
        _CacheSpec(
            cache_id="ollama",
            name="Ollama Local Models",
            category=CacheCategory.AI_ML,
            candidates=tuple(ollama_candidates),
            description="Local LLM weights (use `ollama rm <model>` to remove safely)",
            safe_direct_delete=False,
            warning="Never delete blobs manually; remove specific models with `ollama rm <model>`.",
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
        # --- IDE & Mobile Caches ---
        _CacheSpec(
            cache_id="android_build_cache",
            name="Android Build Cache",
            category=CacheCategory.IDE_MOBILE,
            candidates=(home / ".android" / "build-cache",),
            description="Android SDK/Gradle shared build cache",
        ),
    ]

    if is_mac:
        specs.append(
            _CacheSpec(
                cache_id="xcode_derived_data",
                name="Xcode DerivedData",
                category=CacheCategory.IDE_MOBILE,
                candidates=(home / "Library" / "Developer" / "Xcode" / "DerivedData",),
                description="Xcode intermediate build products and indexes",
            )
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

        # Prefer safe native CLI cleanup commands (e.g., `pnpm store prune`, `uv cache clean`).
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
