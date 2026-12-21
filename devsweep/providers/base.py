"""Core Provider & Plugin Protocol for DevSweep v1.3+."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

from devsweep.models import RiskAssessment


@dataclass(slots=True)
class ProviderTarget:
    """Normalized cleanable resource discovered by any CleanupProvider."""

    provider: str
    identifier: str
    name: str
    category: str
    size_bytes: int
    risk: RiskAssessment
    restorable: bool = False
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass(slots=True)
class ProviderCleanupResult:
    """Outcome of cleaning a single ProviderTarget."""

    target: ProviderTarget
    success: bool
    freed_bytes: int
    action: str
    error: str | None = None


@runtime_checkable
class CleanupProvider(Protocol):
    """Unified interface implemented by built-in and third-party cleanup providers."""

    name: str
    description: str

    def is_available(self) -> bool:
        """Return True if this provider can run in the current environment."""
        ...

    def discover(self, *, paths: Sequence[Path] | None = None) -> list[ProviderTarget]:
        """Discover cleanable targets owned by this provider."""
        ...

    def classify(self, target: ProviderTarget) -> RiskAssessment:
        """Return (or refresh) the four-tier RiskAssessment for a discovered target."""
        ...

    def cleanup(
        self,
        target: ProviderTarget,
        *,
        use_trash: bool = True,
        dry_run: bool = True,
    ) -> ProviderCleanupResult:
        """Clean a single discovered target (defaults to safe dry-run mode)."""
        ...


class BaseCleanupProvider:
    """Convenience base class for custom and third-party CleanupProvider plugins."""

    name: str = "custom"
    description: str = "Custom cleanup provider"

    def is_available(self) -> bool:
        """Providers are available by default unless external tools are required."""
        return True

    def discover(self, *, paths: Sequence[Path] | None = None) -> list[ProviderTarget]:
        """Discover targets; subclasses must override."""
        raise NotImplementedError

    def classify(self, target: ProviderTarget) -> RiskAssessment:
        """Default classification returns the target's existing RiskAssessment."""
        return target.risk

    def cleanup(
        self,
        target: ProviderTarget,
        *,
        use_trash: bool = True,
        dry_run: bool = True,
    ) -> ProviderCleanupResult:
        """Clean a single target; subclasses must override."""
        raise NotImplementedError
