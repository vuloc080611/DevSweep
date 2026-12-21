"""Modular Provider & Plugin Architecture for DevSweep."""

from devsweep.providers.base import (
    BaseCleanupProvider,
    CleanupProvider,
    ProviderCleanupResult,
    ProviderTarget,
)
from devsweep.providers.builtins import (
    BUILTIN_PROVIDERS,
    DockerProvider,
    GlobalCachesProvider,
    HuggingFaceProvider,
    OllamaProvider,
    ProjectArtifactsProvider,
)
from devsweep.providers.registry import (
    PLUGIN_ENTRY_POINT_GROUP,
    ProviderRegistry,
    create_default_registry,
)

__all__ = [
    "BUILTIN_PROVIDERS",
    "PLUGIN_ENTRY_POINT_GROUP",
    "BaseCleanupProvider",
    "CleanupProvider",
    "DockerProvider",
    "GlobalCachesProvider",
    "HuggingFaceProvider",
    "OllamaProvider",
    "ProjectArtifactsProvider",
    "ProviderCleanupResult",
    "ProviderRegistry",
    "ProviderTarget",
    "create_default_registry",
]
