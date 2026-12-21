"""ProviderRegistry and entry-point plugin discovery for DevSweep."""

from __future__ import annotations

import importlib.metadata
import logging
from collections.abc import Sequence
from pathlib import Path

from devsweep.providers.base import CleanupProvider, ProviderTarget
from devsweep.providers.builtins import BUILTIN_PROVIDERS

PLUGIN_ENTRY_POINT_GROUP = "devsweep.providers"

_LOGGER = logging.getLogger(__name__)


class ProviderRegistry:
    """Registry managing built-in and third-party CleanupProvider instances."""

    def __init__(self) -> None:
        self._providers: dict[str, CleanupProvider] = {}

    def register(self, provider: CleanupProvider, *, replace: bool = False) -> None:
        """Register a CleanupProvider under its unique `name`."""
        name = provider.name.strip().lower()
        if not name:
            raise ValueError("Provider name cannot be empty.")
        if name in self._providers and not replace:
            raise ValueError(f"Provider {name!r} is already registered.")
        self._providers[name] = provider

    def unregister(self, name: str) -> bool:
        """Remove a provider by name. Returns True if it existed."""
        return self._providers.pop(name.strip().lower(), None) is not None

    def get(self, name: str) -> CleanupProvider | None:
        """Look up a registered provider by name (case-insensitive)."""
        return self._providers.get(name.strip().lower())

    def list_providers(self, *, available_only: bool = False) -> list[CleanupProvider]:
        """Return registered providers in registration order."""
        providers = list(self._providers.values())
        if available_only:
            return [p for p in providers if p.is_available()]
        return providers

    def discover_all(
        self,
        *,
        paths: Sequence[Path] | None = None,
        provider_names: Sequence[str] | None = None,
    ) -> list[ProviderTarget]:
        """Run discovery across selected (or all available) registered providers."""
        if provider_names is not None:
            selected: list[CleanupProvider] = []
            for raw_name in provider_names:
                provider = self.get(raw_name)
                if provider is None:
                    raise KeyError(f"Unknown provider: {raw_name!r}")
                if provider.is_available():
                    selected.append(provider)
        else:
            selected = self.list_providers(available_only=True)

        targets: list[ProviderTarget] = []
        for provider in selected:
            targets.extend(provider.discover(paths=paths))
        return targets

    def load_entry_points(self, group: str = PLUGIN_ENTRY_POINT_GROUP) -> list[str]:
        """Load third-party providers declared under `entry_points(group=...)`.

        Fault-tolerant: broken or non-conforming plugins are logged and skipped
        rather than crashing the CLI.
        """
        loaded: list[str] = []
        try:
            eps = importlib.metadata.entry_points(group=group)
        except Exception as exc:  # noqa: BLE001  # pragma: no cover - defensive
            _LOGGER.warning("Failed to query entry points for %s: %s", group, exc)
            return loaded

        for ep in eps:
            try:
                obj = ep.load()
                provider = obj() if isinstance(obj, type) else obj
                if not isinstance(provider, CleanupProvider):
                    _LOGGER.warning(
                        "Skipping plugin %r: does not implement CleanupProvider protocol",
                        ep.name,
                    )
                    continue
                self.register(provider, replace=True)
                loaded.append(provider.name)
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning("Failed to load DevSweep plugin %r: %s", ep.name, exc)
        return loaded


def create_default_registry(*, load_plugins: bool = True) -> ProviderRegistry:
    """Create a ProviderRegistry populated with all built-in providers and optional plugins."""
    registry = ProviderRegistry()
    for provider_cls in BUILTIN_PROVIDERS:
        registry.register(provider_cls())
    if load_plugins:
        registry.load_entry_points()
    return registry
