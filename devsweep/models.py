"""Data models for scan results, deletion summaries, and resource metadata."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path


class FolderType(str, Enum):
    """Classification of discovered directories."""

    DIRECTORY = "directory"
    NODE_MODULES = "node_modules"
    VENV = "venv"
    RUST_TARGET = "target"
    BUILD = "build"
    DIST = "dist"
    PYCACHE = "__pycache__"
    NEXT = ".next"
    NUXT = ".nuxt"
    COVERAGE = "coverage"
    PYTEST_CACHE = ".pytest_cache"
    GRADLE = ".gradle"
    TURBO = ".turbo"
    PARCEL_CACHE = ".parcel-cache"
    MYPY_CACHE = ".mypy_cache"
    RUFF_CACHE = ".ruff_cache"
    OTHER = "other"


@dataclass(slots=True)
class ScanResult:
    """Represents a scanned directory entry and its computed metadata."""

    path: Path
    size_bytes: int
    folder_type: FolderType | str
    modified_time: datetime


@dataclass(slots=True)
class ScanSummary:
    """Aggregated summary of a directory scan."""

    total_size: int
    items: list[ScanResult] = field(default_factory=list)
    skipped_errors: list[tuple[Path, str]] = field(default_factory=list)

    @property
    def count(self) -> int:
        """Return the number of discovered items."""
        return len(self.items)


@dataclass(slots=True)
class DeleteResult:
    """Aggregated outcome of a folder cleanup operation."""

    deleted: list[Path] = field(default_factory=list)
    failed: list[tuple[Path, str]] = field(default_factory=list)
    skipped: list[tuple[Path, str]] = field(default_factory=list)
    freed_bytes: int = 0

    @property
    def deleted_count(self) -> int:
        """Return the number of successfully deleted folders."""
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
