"""Data models for scan results, deletion summaries, caches, AI models, stats, and Docker."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path

SCHEMA_VERSION = "1.2"


class RiskLevel(str, Enum):
    """Four-tier cleanup risk classification shared across all DevSweep providers."""

    SAFE = "safe"
    REGENERABLE = "regenerable"
    CAUTION = "caution"
    PROTECTED = "protected"


@dataclass(frozen=True, slots=True)
class RiskAssessment:
    """Structured risk classification with human-readable explanation and recommendation."""

    level: RiskLevel
    reason: str
    recommended_action: str


class CleanMode(str, Enum):
    """What happens to a folder when it is cleaned."""

    HOLD = "hold"  # moved to DevSweep's holding area; `devsweep undo` puts it back
    TRASH = "trash"
    PERMANENT = "permanent"


class CleanupStatus(str, Enum):
    """Transactional outcome of a cleanup run."""

    SUCCESS = "success"
    PARTIAL_SUCCESS = "partial_success"
    FAILED = "failed"
    NOTHING_TO_CLEAN = "nothing_to_clean"
    DRY_RUN = "dry_run"


@dataclass(slots=True)
class CleanupItemRecord:
    """Per-item transaction log entry recorded during a cleanup run."""

    path: str
    size_bytes: int
    risk_level: str
    action: str
    outcome: str
    restorable: bool
    timestamp: str
    error: str | None = None


class FolderType(str, Enum):
    """Classification of discovered developer build and cache directories."""

    DIRECTORY = "directory"
    NODE_MODULES = "node_modules"
    VENV = "venv"
    RUST_TARGET = "target"
    BUILD = "build"
    DIST = "dist"
    OUT = "out"
    PYCACHE = "__pycache__"
    NEXT = ".next"
    NUXT = ".nuxt"
    SVELTE_KIT = ".svelte-kit"
    ASTRO = ".astro"
    VITE = ".vite"
    ANGULAR = ".angular"
    EXPO = ".expo"
    NX = ".nx"
    DOCUSAURUS = ".docusaurus"
    STORYBOOK = "storybook-static"
    PLAYWRIGHT_REPORT = "playwright-report"
    TEST_RESULTS = "test-results"
    COVERAGE = "coverage"
    PYTEST_CACHE = ".pytest_cache"
    GRADLE = ".gradle"
    TURBO = ".turbo"
    PARCEL_CACHE = ".parcel-cache"
    MYPY_CACHE = ".mypy_cache"
    RUFF_CACHE = ".ruff_cache"
    TOX = ".tox"
    NOX = ".nox"
    HYPOTHESIS = ".hypothesis"
    DART_TOOL = ".dart_tool"
    TERRAFORM = ".terraform"
    DOTNET_BIN = "bin"
    DOTNET_OBJ = "obj"
    ZIG_CACHE = ".zig-cache"
    ZIG_OUT = "zig-out"
    ELIXIR_BUILD = "_build"
    ELIXIR_DEPS = "deps"
    HASKELL_STACK = ".stack-work"
    HASKELL_DIST = "dist-newstyle"
    CMAKE_BUILD = "cmake-build"
    PODS = "Pods"
    GODOT = ".godot"
    CDK_OUT = "cdk.out"
    AWS_SAM = ".aws-sam"
    SERVERLESS = ".serverless"
    CUSTOM = "custom"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class CustomRule:
    """User-defined cleanable directory rule declared via `[[custom_rules]]` in `devsweep.toml`."""

    name: str
    dirs: tuple[str, ...]
    markers: tuple[str, ...] = ()
    risk: RiskLevel = RiskLevel.REGENERABLE


@dataclass(slots=True)
class ScanResult:
    """Represents a scanned directory entry and its computed metadata."""

    path: Path
    size_bytes: int
    folder_type: FolderType | str
    modified_time: datetime
    project_modified_time: datetime | None = None
    marker_verified: bool = True
    risk_level: RiskLevel = RiskLevel.REGENERABLE
    risk_reason: str = ""
    in_use: bool = False
    in_use_reason: str | None = None
    # Size as other tools show it. `size_bytes` leaves out files shared with folders that stay.
    apparent_bytes: int = 0
    rebuild_command: str | None = None
    rebuild_note: str = ""

    @property
    def shared_bytes(self) -> int:
        """Bytes that stay on disk because another folder uses the same files (hard links)."""
        return max(0, self.apparent_bytes - self.size_bytes)

    @property
    def activity_time(self) -> datetime:
        """Return project-level activity timestamp if available, else folder mtime."""
        return self.project_modified_time or self.modified_time


@dataclass(slots=True)
class ScanSummary:
    """Aggregated summary of a directory scan."""

    total_size: int
    items: list[ScanResult] = field(default_factory=list)
    skipped_errors: list[tuple[Path, str]] = field(default_factory=list)
    skipped_tracked: list[Path] = field(default_factory=list)
    skipped_active_venvs: list[Path] = field(default_factory=list)
    skipped_dirty: list[Path] = field(default_factory=list)

    @property
    def count(self) -> int:
        """Return the number of discovered items."""
        return len(self.items)


@dataclass(slots=True)
class DeleteResult:
    """Aggregated transactional outcome of a folder cleanup operation."""

    deleted: list[Path] = field(default_factory=list)
    failed: list[tuple[Path, str]] = field(default_factory=list)
    skipped: list[tuple[Path, str]] = field(default_factory=list)
    freed_bytes: int = 0
    used_trash: bool = False
    dry_run: bool = False
    mode: CleanMode = CleanMode.PERMANENT
    hold_id: str | None = None
    disk_freed_bytes: int | None = None
    records: list[CleanupItemRecord] = field(default_factory=list)

    @property
    def deleted_count(self) -> int:
        """Return the number of successfully deleted or trashed folders."""
        return len(self.deleted)

    @property
    def failed_count(self) -> int:
        """Return the number of folders that failed to delete."""
        return len(self.failed)

    @property
    def skipped_count(self) -> int:
        """Return the number of folders skipped due to safety checks."""
        return len(self.skipped)

    @property
    def has_errors(self) -> bool:
        """Return True if any deletions failed."""
        return bool(self.failed)

    @property
    def status(self) -> CleanupStatus:
        """Return the exact transactional status of this cleanup run."""
        if self.dry_run:
            return CleanupStatus.DRY_RUN
        if self.deleted and self.failed:
            return CleanupStatus.PARTIAL_SUCCESS
        if self.failed and not self.deleted:
            return CleanupStatus.FAILED
        if self.deleted:
            return CleanupStatus.SUCCESS
        return CleanupStatus.NOTHING_TO_CLEAN


class DockerResourceType(str, Enum):
    """Classification of cleanable Docker resources."""

    IMAGE = "image"
    CONTAINER = "container"
    VOLUME = "volume"
    BUILD_CACHE = "build_cache"


@dataclass(slots=True)
class DockerResource:
    """Represents a single unused or reclaimable Docker resource."""

    resource_id: str
    name: str
    resource_type: DockerResourceType
    size_bytes: int
    status: str = ""
    is_named_volume: bool = False


@dataclass(slots=True)
class DockerCleanResult:
    """Aggregated outcome of a Docker cleanup operation."""

    cleaned: list[DockerResource] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    reclaimed_bytes: int = 0

    @property
    def cleaned_count(self) -> int:
        """Return the number of successfully cleaned Docker resources."""
        return len(self.cleaned)

    @property
    def failed_count(self) -> int:
        """Return the number of Docker resources that failed to clean."""
        return len(self.failed)

    @property
    def skipped_count(self) -> int:
        """Return the number of skipped Docker resources."""
        return len(self.skipped)

    @property
    def has_errors(self) -> bool:
        """Return True if any Docker cleanup operations failed."""
        return bool(self.failed)


class CacheCategory(str, Enum):
    """Category of global developer or AI/ML cache."""

    AI_ML = "ai_ml"
    PACKAGE_MANAGER = "package_manager"
    BROWSER = "browser"
    IDE_MOBILE = "ide_mobile"


@dataclass(slots=True)
class GlobalCacheItem:
    """Represents a discovered global package manager, browser, IDE, or AI/ML cache."""

    cache_id: str
    name: str
    category: CacheCategory
    path: Path
    size_bytes: int
    description: str
    native_clean_cmd: tuple[str, ...] | None = None
    safe_direct_delete: bool = True
    warning: str | None = None


@dataclass(slots=True)
class GlobalCleanResult:
    """Aggregated outcome of a global developer/AI cache cleanup operation."""

    cleaned: list[GlobalCacheItem] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    reclaimed_bytes: int = 0
    used_trash: bool = False

    @property
    def cleaned_count(self) -> int:
        """Return the number of successfully cleaned global caches."""
        return len(self.cleaned)

    @property
    def failed_count(self) -> int:
        """Return the number of global caches that failed to clean."""
        return len(self.failed)

    @property
    def skipped_count(self) -> int:
        """Return the number of skipped global caches."""
        return len(self.skipped)

    @property
    def has_errors(self) -> bool:
        """Return True if any global cache cleanup operations failed."""
        return bool(self.failed)


@dataclass(slots=True)
class OllamaModel:
    """Represents a single local Ollama model reported by `ollama list`."""

    name: str
    model_id: str
    size_bytes: int
    modified: str = ""


@dataclass(slots=True)
class HuggingFaceRepoItem:
    """Represents a single cached HuggingFace Hub model or dataset repository."""

    repo_id: str
    repo_type: str
    path: Path
    size_bytes: int
    modified_time: datetime


@dataclass(slots=True)
class SweepHistoryEntry:
    """Single recorded cleanup transaction stored for `devsweep stats` and `devsweep history`."""

    timestamp: str
    command: str
    items_cleaned: int
    freed_bytes: int
    used_trash: bool = False
    cleanup_id: str = ""
    status: str = CleanupStatus.SUCCESS.value
    failed_count: int = 0
    skipped_count: int = 0
    restorable: bool = False
    hold_id: str | None = None
    items: list[CleanupItemRecord] = field(default_factory=list)
