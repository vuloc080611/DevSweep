"""DevSweep — safe developer workspace, AI/ML cache, and Docker cleanup toolkit.

Public Python SDK exports for programmatic automation and scripting.
"""

__version__ = "0.6.0"

from devsweep.caches import (
    clean_global_caches,
    clean_huggingface_repos,
    list_ollama_models,
    remove_ollama_models,
    scan_global_caches,
    scan_huggingface_repos,
)
from devsweep.cleaner import delete_folders
from devsweep.config import DevSweepConfig, load_config, validate_config_file
from devsweep.docker import clean_docker_resources, scan_docker_resources
from devsweep.errors import ConfigValidationError, DevSweepError, ExitCode
from devsweep.models import (
    SCHEMA_VERSION,
    CustomRule,
    DockerResource,
    FolderType,
    GlobalCacheItem,
    HuggingFaceRepoItem,
    OllamaModel,
    ScanResult,
)
from devsweep.scanner import scan_directory, scan_paths

__all__ = [
    "SCHEMA_VERSION",
    "ConfigValidationError",
    "CustomRule",
    "DevSweepConfig",
    "DevSweepError",
    "DockerResource",
    "ExitCode",
    "FolderType",
    "GlobalCacheItem",
    "HuggingFaceRepoItem",
    "OllamaModel",
    "ScanResult",
    "__version__",
    "clean_docker_resources",
    "clean_global_caches",
    "clean_huggingface_repos",
    "delete_folders",
    "list_ollama_models",
    "load_config",
    "remove_ollama_models",
    "scan_directory",
    "scan_docker_resources",
    "scan_global_caches",
    "scan_huggingface_repos",
    "scan_paths",
    "validate_config_file",
]
