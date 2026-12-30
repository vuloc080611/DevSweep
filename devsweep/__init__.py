"""DevSweep — safe developer workspace, AI/ML cache, and Docker cleanup toolkit.

Public Python SDK exports for programmatic automation and scripting.
"""

__version__ = "2.0.0"

from devsweep.activity import detect_directory_in_use
from devsweep.audit_history import (
    AuditCategoryDiff,
    AuditComparison,
    AuditSnapshot,
    build_audit_snapshot,
    compare_audit_snapshots,
    load_audit_snapshots,
    record_audit_snapshot,
)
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
from devsweep.history import get_history_entry, load_history
from devsweep.hold import Hold, find_hold, list_holds, purge_holds, restore_hold
from devsweep.models import (
    SCHEMA_VERSION,
    CleanMode,
    CleanupItemRecord,
    CleanupStatus,
    CustomRule,
    DockerResource,
    FolderType,
    GlobalCacheItem,
    HuggingFaceRepoItem,
    OllamaModel,
    RiskAssessment,
    RiskLevel,
    ScanResult,
)
from devsweep.plan import Plan, PlanItem, build_plan, load_plan, save_plan
from devsweep.providers import (
    PLUGIN_ENTRY_POINT_GROUP,
    BaseCleanupProvider,
    CleanupProvider,
    DockerProvider,
    GlobalCachesProvider,
    HuggingFaceProvider,
    OllamaProvider,
    ProjectArtifactsProvider,
    ProviderCleanupResult,
    ProviderRegistry,
    ProviderTarget,
    create_default_registry,
)
from devsweep.recommend import (
    CleanupRecommendation,
    RecommendationSummary,
    build_cleanup_recommendations,
)
from devsweep.risk import classify_risk, filter_by_max_risk
from devsweep.rules import (
    PathVerdict,
    RuleInfo,
    explain_directory_rule,
    explain_path,
    list_active_rules,
)
from devsweep.scanner import scan_directory, scan_paths
from devsweep.schedule import generate_schedule_snippet
from devsweep.worktrees import Worktree, find_worktrees

__all__ = [
    "PLUGIN_ENTRY_POINT_GROUP",
    "SCHEMA_VERSION",
    "AuditCategoryDiff",
    "AuditComparison",
    "AuditSnapshot",
    "BaseCleanupProvider",
    "CleanMode",
    "CleanupItemRecord",
    "CleanupProvider",
    "CleanupRecommendation",
    "CleanupStatus",
    "ConfigValidationError",
    "CustomRule",
    "DevSweepConfig",
    "DevSweepError",
    "DockerProvider",
    "DockerResource",
    "ExitCode",
    "FolderType",
    "GlobalCacheItem",
    "GlobalCachesProvider",
    "Hold",
    "HuggingFaceProvider",
    "HuggingFaceRepoItem",
    "OllamaModel",
    "OllamaProvider",
    "PathVerdict",
    "Plan",
    "PlanItem",
    "ProjectArtifactsProvider",
    "ProviderCleanupResult",
    "ProviderRegistry",
    "ProviderTarget",
    "RecommendationSummary",
    "RiskAssessment",
    "RiskLevel",
    "RuleInfo",
    "ScanResult",
    "Worktree",
    "__version__",
    "build_audit_snapshot",
    "build_cleanup_recommendations",
    "build_plan",
    "classify_risk",
    "clean_docker_resources",
    "clean_global_caches",
    "clean_huggingface_repos",
    "compare_audit_snapshots",
    "create_default_registry",
    "delete_folders",
    "detect_directory_in_use",
    "explain_directory_rule",
    "explain_path",
    "filter_by_max_risk",
    "find_hold",
    "find_worktrees",
    "generate_schedule_snippet",
    "get_history_entry",
    "list_active_rules",
    "list_holds",
    "list_ollama_models",
    "load_audit_snapshots",
    "load_config",
    "load_history",
    "load_plan",
    "purge_holds",
    "record_audit_snapshot",
    "remove_ollama_models",
    "restore_hold",
    "save_plan",
    "scan_directory",
    "scan_docker_resources",
    "scan_global_caches",
    "scan_huggingface_repos",
    "scan_paths",
    "validate_config_file",
]
