"""Unified four-tier Risk Classification Engine for DevSweep v1.1+."""

from __future__ import annotations

from collections.abc import Sequence

from devsweep.models import (
    CacheCategory,
    CustomRule,
    DockerResource,
    DockerResourceType,
    FolderType,
    GlobalCacheItem,
    HuggingFaceRepoItem,
    OllamaModel,
    RiskAssessment,
    RiskLevel,
    ScanResult,
)

RISK_ORDER: dict[RiskLevel, int] = {
    RiskLevel.SAFE: 1,
    RiskLevel.REGENERABLE: 2,
    RiskLevel.CAUTION: 3,
    RiskLevel.PROTECTED: 4,
}

# Pure transient caches and generated test/lint artifacts recreated in seconds.
_SAFE_FOLDER_TYPES: frozenset[FolderType] = frozenset(
    {
        FolderType.PYCACHE,
        FolderType.PYTEST_CACHE,
        FolderType.MYPY_CACHE,
        FolderType.RUFF_CACHE,
        FolderType.HYPOTHESIS,
        FolderType.VITE,
        FolderType.TURBO,
        FolderType.PARCEL_CACHE,
        FolderType.NX,
        FolderType.COVERAGE,
        FolderType.TEST_RESULTS,
        FolderType.PLAYWRIGHT_REPORT,
        FolderType.ZIG_CACHE,
    }
)

# Output directories that can occasionally contain release artifacts or unverified folders.
_CAUTION_IF_UNVERIFIED_TYPES: frozenset[FolderType] = frozenset(
    {
        FolderType.DIST,
        FolderType.BUILD,
        FolderType.OUT,
        FolderType.CUSTOM,
        FolderType.OTHER,
    }
)

_CLEANABLE_RISK_LEVELS: tuple[RiskLevel, ...] = (
    RiskLevel.SAFE,
    RiskLevel.REGENERABLE,
    RiskLevel.CAUTION,
)


def parse_risk_level(raw: str, *, allow_protected: bool = False) -> RiskLevel:
    """Parse a user-supplied risk level string into RiskLevel."""
    cleaned = raw.strip().lower()
    allowed = tuple(RiskLevel) if allow_protected else _CLEANABLE_RISK_LEVELS
    for level in allowed:
        if level.value == cleaned:
            return level
    supported = ", ".join(level.value for level in allowed)
    raise ValueError(f"Unknown risk level: {raw!r}. Supported: {supported}")


def is_within_max_risk(level: RiskLevel, max_risk: RiskLevel) -> bool:
    """Return True if `level` is at or below `max_risk`."""
    return RISK_ORDER[level] <= RISK_ORDER[max_risk]


def _resolve_folder_type(folder_type: FolderType | str) -> FolderType | None:
    if isinstance(folder_type, FolderType):
        return folder_type
    try:
        return FolderType(str(folder_type))
    except ValueError:
        return None


def classify_folder_risk(
    folder_type: FolderType | str,
    *,
    marker_verified: bool = True,
    custom_rules: Sequence[CustomRule] = (),
    folder_name: str | None = None,
    in_use: bool = False,
    in_use_reason: str | None = None,
) -> RiskAssessment:
    """Classify a discovered project artifact into one of the four risk tiers."""
    if in_use:
        detail = in_use_reason or "Active lockfile or recent runtime writes detected."
        return RiskAssessment(
            level=RiskLevel.PROTECTED,
            reason=f"Directory appears in use: {detail}",
            recommended_action="Skip while project is running (or close process first)",
        )

    ft = _resolve_folder_type(folder_type)

    # Check matching custom rule risk first when folder_type is custom or rule name matches.
    for rule in custom_rules:
        if str(folder_type) == rule.name or (
            folder_name is not None and folder_name in rule.dirs
        ):
            if rule.risk == RiskLevel.SAFE:
                return RiskAssessment(
                    level=RiskLevel.SAFE,
                    reason=f"Custom rule '{rule.name}' marked safe to regenerate.",
                    recommended_action="Clean safely",
                )
            if rule.risk == RiskLevel.CAUTION:
                return RiskAssessment(
                    level=RiskLevel.CAUTION,
                    reason=f"Custom rule '{rule.name}' marked caution; verify contents before removal.",
                    recommended_action="Move to Trash or inspect first",
                )
            return RiskAssessment(
                level=RiskLevel.REGENERABLE,
                reason=f"Custom rule '{rule.name}' regenerable artifact.",
                recommended_action="Move to Trash",
            )

    if ft in _SAFE_FOLDER_TYPES:
        return RiskAssessment(
            level=RiskLevel.SAFE,
            reason=f"Transient tool/build cache ({ft.value}); recreated automatically in seconds.",
            recommended_action="Clean safely",
        )

    if ft == FolderType.VENV:
        return RiskAssessment(
            level=RiskLevel.REGENERABLE,
            reason="Python virtualenv; regenerable from lockfile/pyproject, but manual installs will be lost.",
            recommended_action="Move to Trash (verify lockfile exists)",
        )

    if ft == FolderType.NODE_MODULES:
        return RiskAssessment(
            level=RiskLevel.REGENERABLE,
            reason="Node.js dependency directory; reinstallable via package manager.",
            recommended_action="Move to Trash",
        )

    if ft in _CAUTION_IF_UNVERIFIED_TYPES and (
        not marker_verified or ft in {FolderType.DIST, FolderType.BUILD}
    ):
        reason = (
            f"Output directory ({ft.value}) without verified project marker; may hold user data."
            if not marker_verified
            else f"Build output directory ({ft.value}); verify no release assets are needed."
        )
        return RiskAssessment(
            level=RiskLevel.CAUTION,
            reason=reason,
            recommended_action="Review contents or Move to Trash",
        )

    if ft == FolderType.TERRAFORM:
        return RiskAssessment(
            level=RiskLevel.CAUTION,
            reason="Terraform provider/plugin cache; re-initializing requires `terraform init` and network access.",
            recommended_action="Review before cleaning",
        )

    label = ft.value if ft is not None else str(folder_type)
    return RiskAssessment(
        level=RiskLevel.REGENERABLE,
        reason=f"Reproducible build/dependency directory ({label}); rebuilding takes time.",
        recommended_action="Move to Trash",
    )


def classify_global_cache_risk(item: GlobalCacheItem) -> RiskAssessment:
    """Classify a global package, IDE, browser, or AI/ML cache item."""
    if item.category == CacheCategory.AI_ML:
        return RiskAssessment(
            level=RiskLevel.CAUTION,
            reason="AI/ML model weights or dataset cache; re-downloading multi-GB weights can take hours.",
            recommended_action="Review unused models only",
        )
    if item.category == CacheCategory.IDE_MOBILE:
        return RiskAssessment(
            level=RiskLevel.CAUTION if not item.safe_direct_delete else RiskLevel.REGENERABLE,
            reason=item.warning or "IDE/mobile cache; next launch may re-index or rebuild SDK caches.",
            recommended_action="Review before cleaning",
        )
    if item.category == CacheCategory.BROWSER:
        return RiskAssessment(
            level=RiskLevel.SAFE,
            reason="Browser HTTP/code cache; recreated automatically during browsing.",
            recommended_action="Clean safely (close browser first)",
        )
    return RiskAssessment(
        level=RiskLevel.REGENERABLE,
        reason="Global package manager download cache; packages will be re-fetched on next install.",
        recommended_action="Clean safely",
    )


def classify_docker_risk(resource: DockerResource) -> RiskAssessment:
    """Classify a discovered Docker resource."""
    if resource.resource_type == DockerResourceType.VOLUME and resource.is_named_volume:
        return RiskAssessment(
            level=RiskLevel.PROTECTED,
            reason="Named Docker volume may store persistent database or application data.",
            recommended_action="Keep unless confirmed obsolete",
        )
    if resource.resource_type == DockerResourceType.VOLUME:
        return RiskAssessment(
            level=RiskLevel.CAUTION,
            reason="Anonymous Docker volume; deletion is permanent and cannot be restored from Trash.",
            recommended_action="Review before pruning",
        )
    if resource.resource_type == DockerResourceType.BUILD_CACHE:
        return RiskAssessment(
            level=RiskLevel.SAFE,
            reason="Docker build layer cache; safely rebuilt on next `docker build`.",
            recommended_action="Clean safely",
        )
    return RiskAssessment(
        level=RiskLevel.REGENERABLE,
        reason=f"Unused Docker {resource.resource_type.value}; re-pullable/recreatable but permanent.",
        recommended_action="Review and prune",
    )


def classify_ollama_risk(model: OllamaModel) -> RiskAssessment:
    """Classify a local Ollama LLM model."""
    return RiskAssessment(
        level=RiskLevel.CAUTION,
        reason=f"Local LLM weights ({model.name}); `ollama rm` is permanent and re-pulling takes time.",
        recommended_action="Keep active models; remove unused only",
    )


def classify_huggingface_risk(repo: HuggingFaceRepoItem) -> RiskAssessment:
    """Classify a cached HuggingFace Hub model/dataset repository."""
    return RiskAssessment(
        level=RiskLevel.CAUTION,
        reason=f"Cached HuggingFace {repo.repo_type} ({repo.repo_id}); re-downloading large weights is slow.",
        recommended_action="Move to Trash or keep active repos",
    )


def classify_risk(target: object) -> RiskAssessment:
    """Dispatch risk classification for any public DevSweep model object."""
    if isinstance(target, ScanResult):
        return classify_folder_risk(
            target.folder_type,
            marker_verified=target.marker_verified,
            folder_name=target.path.name,
            in_use=target.in_use,
            in_use_reason=target.in_use_reason,
        )
    if isinstance(target, GlobalCacheItem):
        return classify_global_cache_risk(target)
    if isinstance(target, DockerResource):
        return classify_docker_risk(target)
    if isinstance(target, OllamaModel):
        return classify_ollama_risk(target)
    if isinstance(target, HuggingFaceRepoItem):
        return classify_huggingface_risk(target)
    raise TypeError(f"Unsupported target type for risk classification: {type(target).__name__}")


def filter_by_max_risk(items: Sequence[ScanResult], max_risk: RiskLevel) -> list[ScanResult]:
    """Return only ScanResult items whose risk_level is <= max_risk."""
    return [item for item in items if is_within_max_risk(item.risk_level, max_risk)]


def summarize_risk_breakdown(
    entries: Sequence[tuple[RiskLevel, int]],
) -> dict[str, dict[str, int]]:
    """Aggregate item count and byte total per RiskLevel."""
    summary: dict[str, dict[str, int]] = {
        level.value: {"count": 0, "size_bytes": 0} for level in RiskLevel
    }
    for level, size_bytes in entries:
        bucket = summary[level.value]
        bucket["count"] += 1
        bucket["size_bytes"] += max(0, size_bytes)
    return summary
