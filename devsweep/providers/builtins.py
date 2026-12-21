"""Built-in CleanupProvider adapters wrapping DevSweep's core engines."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from devsweep.caches import (
    check_ollama_available,
    clean_global_caches,
    clean_huggingface_repos,
    list_ollama_models,
    remove_ollama_models,
    scan_global_caches,
    scan_huggingface_repos,
)
from devsweep.cleaner import delete_folders
from devsweep.docker import (
    check_docker_available,
    clean_docker_resources,
    scan_docker_resources,
)
from devsweep.models import (
    DockerResource,
    GlobalCacheItem,
    HuggingFaceRepoItem,
    OllamaModel,
    RiskLevel,
    ScanResult,
)
from devsweep.providers.base import (
    BaseCleanupProvider,
    ProviderCleanupResult,
    ProviderTarget,
)
from devsweep.risk import classify_risk
from devsweep.scanner import scan_paths


class ProjectArtifactsProvider(BaseCleanupProvider):
    """Discovers and cleans project-level build artifacts across 42+ developer stacks."""

    name = "projects"
    description = "Project build artifacts & dependency directories across 42+ stacks"

    def discover(self, *, paths: Sequence[Path] | None = None) -> list[ProviderTarget]:
        scan_roots = list(paths) if paths else [Path.cwd()]
        results = scan_paths(scan_roots)
        targets: list[ProviderTarget] = []
        for item in results:
            risk = classify_risk(item)
            targets.append(
                ProviderTarget(
                    provider=self.name,
                    identifier=str(item.path),
                    name=item.path.name,
                    category=str(item.folder_type),
                    size_bytes=item.size_bytes,
                    risk=risk,
                    restorable=True,
                    metadata={"item": item, "path": str(item.path)},
                )
            )
        return targets

    def cleanup(
        self,
        target: ProviderTarget,
        *,
        use_trash: bool = True,
        dry_run: bool = True,
    ) -> ProviderCleanupResult:
        raw_item = target.metadata.get("item")
        if not isinstance(raw_item, ScanResult):
            return ProviderCleanupResult(
                target=target,
                success=False,
                freed_bytes=0,
                action="skipped",
                error="Missing ScanResult payload on target.",
            )
        if target.risk.level == RiskLevel.PROTECTED:
            return ProviderCleanupResult(
                target=target,
                success=False,
                freed_bytes=0,
                action="skipped",
                error=f"Protected target cannot be deleted: {target.risk.reason}",
            )
        summary = delete_folders([raw_item.path], dry_run=dry_run, use_trash=use_trash)
        action = "dry_run" if dry_run else ("trash" if use_trash else "permanent")
        success = (
            summary.failed_count == 0
            if dry_run
            else (summary.failed_count == 0 and summary.skipped_count == 0)
        )
        err = (
            summary.failed[0][1]
            if summary.failed
            else (None if dry_run else (summary.skipped[0][1] if summary.skipped else None))
        )
        return ProviderCleanupResult(
            target=target,
            success=success,
            freed_bytes=summary.freed_bytes,
            action=action,
            error=err,
        )


class GlobalCachesProvider(BaseCleanupProvider):
    """Discovers and cleans OS-level package manager, IDE, browser, and AI caches."""

    name = "global_caches"
    description = "Global package manager, IDE, browser, and AI/ML caches (31 locations)"

    def discover(self, *, paths: Sequence[Path] | None = None) -> list[ProviderTarget]:
        del paths
        items = scan_global_caches()
        targets: list[ProviderTarget] = []
        for item in items:
            risk = classify_risk(item)
            targets.append(
                ProviderTarget(
                    provider=self.name,
                    identifier=str(item.path),
                    name=item.name,
                    category=item.category.value,
                    size_bytes=item.size_bytes,
                    risk=risk,
                    restorable=item.native_clean_cmd is None,
                    metadata={"item": item, "path": str(item.path)},
                )
            )
        return targets

    def cleanup(
        self,
        target: ProviderTarget,
        *,
        use_trash: bool = True,
        dry_run: bool = True,
    ) -> ProviderCleanupResult:
        raw_item = target.metadata.get("item")
        if not isinstance(raw_item, GlobalCacheItem):
            return ProviderCleanupResult(
                target=target,
                success=False,
                freed_bytes=0,
                action="skipped",
                error="Missing GlobalCacheItem payload on target.",
            )
        summary = clean_global_caches([raw_item], dry_run=dry_run, use_trash=use_trash)
        action = (
            "dry_run"
            if dry_run
            else (
                "command"
                if raw_item.native_clean_cmd
                else ("trash" if use_trash else "permanent")
            )
        )
        err = (
            summary.failed[0][1]
            if summary.failed
            else (None if dry_run else (summary.skipped[0][1] if summary.skipped else None))
        )
        return ProviderCleanupResult(
            target=target,
            success=(
                summary.failed_count == 0
                if dry_run
                else (summary.failed_count == 0 and summary.skipped_count == 0)
            ),
            freed_bytes=summary.reclaimed_bytes,
            action=action,
            error=err,
        )


class DockerProvider(BaseCleanupProvider):
    """Discovers and cleans unused Docker containers, images, volumes, and build cache."""

    name = "docker"
    description = "Unused Docker images, containers, anonymous volumes, and build cache"

    def is_available(self) -> bool:
        available, _ = check_docker_available()
        return available

    def discover(self, *, paths: Sequence[Path] | None = None) -> list[ProviderTarget]:
        del paths
        if not self.is_available():
            return []
        resources = scan_docker_resources()
        targets: list[ProviderTarget] = []
        for res in resources:
            risk = classify_risk(res)
            targets.append(
                ProviderTarget(
                    provider=self.name,
                    identifier=res.resource_id,
                    name=res.name,
                    category=res.resource_type.value,
                    size_bytes=res.size_bytes,
                    risk=risk,
                    restorable=False,
                    metadata={"item": res},
                )
            )
        return targets

    def cleanup(
        self,
        target: ProviderTarget,
        *,
        use_trash: bool = True,
        dry_run: bool = True,
    ) -> ProviderCleanupResult:
        del use_trash
        raw_item = target.metadata.get("item")
        if not isinstance(raw_item, DockerResource):
            return ProviderCleanupResult(
                target=target,
                success=False,
                freed_bytes=0,
                action="skipped",
                error="Missing DockerResource payload on target.",
            )
        if target.risk.level == RiskLevel.PROTECTED:
            return ProviderCleanupResult(
                target=target,
                success=False,
                freed_bytes=0,
                action="skipped",
                error=f"Protected Docker resource skipped: {target.risk.reason}",
            )
        summary = clean_docker_resources([raw_item], dry_run=dry_run)
        err = (
            summary.failed[0][1]
            if summary.failed
            else (None if dry_run else (summary.skipped[0][1] if summary.skipped else None))
        )
        return ProviderCleanupResult(
            target=target,
            success=(
                summary.failed_count == 0
                if dry_run
                else (summary.failed_count == 0 and summary.skipped_count == 0)
            ),
            freed_bytes=summary.reclaimed_bytes,
            action="dry_run" if dry_run else "command",
            error=err,
        )


class OllamaProvider(BaseCleanupProvider):
    """Discovers and safely removes local Ollama LLM models via `ollama rm`."""

    name = "ollama"
    description = "Local Ollama LLM models (safe per-model removal via `ollama rm`)"

    def is_available(self) -> bool:
        available, _ = check_ollama_available()
        return available

    def discover(self, *, paths: Sequence[Path] | None = None) -> list[ProviderTarget]:
        del paths
        if not self.is_available():
            return []
        models = list_ollama_models()
        targets: list[ProviderTarget] = []
        for model in models:
            risk = classify_risk(model)
            targets.append(
                ProviderTarget(
                    provider=self.name,
                    identifier=model.name,
                    name=model.name,
                    category="ollama",
                    size_bytes=model.size_bytes,
                    risk=risk,
                    restorable=False,
                    metadata={"item": model},
                )
            )
        return targets

    def cleanup(
        self,
        target: ProviderTarget,
        *,
        use_trash: bool = True,
        dry_run: bool = True,
    ) -> ProviderCleanupResult:
        del use_trash
        raw_item = target.metadata.get("item")
        if not isinstance(raw_item, OllamaModel):
            return ProviderCleanupResult(
                target=target,
                success=False,
                freed_bytes=0,
                action="skipped",
                error="Missing OllamaModel payload on target.",
            )
        _removed, failed, reclaimed = remove_ollama_models([raw_item], dry_run=dry_run)
        err = failed[0][1] if failed else None
        return ProviderCleanupResult(
            target=target,
            success=len(failed) == 0,
            freed_bytes=reclaimed,
            action="dry_run" if dry_run else "command",
            error=err,
        )


class HuggingFaceProvider(BaseCleanupProvider):
    """Discovers and cleans cached HuggingFace Hub models, datasets, and spaces."""

    name = "huggingface"
    description = "Per-repository HuggingFace Hub models, datasets, and spaces cache"

    def discover(self, *, paths: Sequence[Path] | None = None) -> list[ProviderTarget]:
        del paths
        repos = scan_huggingface_repos()
        targets: list[ProviderTarget] = []
        for repo in repos:
            risk = classify_risk(repo)
            targets.append(
                ProviderTarget(
                    provider=self.name,
                    identifier=repo.repo_id,
                    name=repo.repo_id,
                    category=repo.repo_type,
                    size_bytes=repo.size_bytes,
                    risk=risk,
                    restorable=True,
                    metadata={"item": repo, "path": str(repo.path)},
                )
            )
        return targets

    def cleanup(
        self,
        target: ProviderTarget,
        *,
        use_trash: bool = True,
        dry_run: bool = True,
    ) -> ProviderCleanupResult:
        raw_item = target.metadata.get("item")
        if not isinstance(raw_item, HuggingFaceRepoItem):
            return ProviderCleanupResult(
                target=target,
                success=False,
                freed_bytes=0,
                action="skipped",
                error="Missing HuggingFaceRepoItem payload on target.",
            )
        _cleaned, failed, reclaimed = clean_huggingface_repos(
            [raw_item], dry_run=dry_run, use_trash=use_trash
        )
        action = "dry_run" if dry_run else ("trash" if use_trash else "permanent")
        err = failed[0][1] if failed else None
        return ProviderCleanupResult(
            target=target,
            success=len(failed) == 0,
            freed_bytes=reclaimed,
            action=action,
            error=err,
        )


BUILTIN_PROVIDERS: tuple[type[BaseCleanupProvider], ...] = (
    ProjectArtifactsProvider,
    GlobalCachesProvider,
    DockerProvider,
    OllamaProvider,
    HuggingFaceProvider,
)
