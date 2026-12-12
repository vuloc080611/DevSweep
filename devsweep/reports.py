"""Markdown (GFM) and CSV report exporters for DevSweep v1.0."""

import csv
from collections.abc import Sequence
from datetime import datetime, timezone
from io import StringIO

from devsweep.display import sort_scan_results
from devsweep.models import (
    CacheCategory,
    DockerResource,
    FolderType,
    GlobalCacheItem,
    ScanResult,
)
from devsweep.utils import format_age, format_size

VALID_EXPORT_FORMATS: tuple[str, ...] = ("table", "json", "md", "markdown", "csv")


def normalize_export_format(raw: str | None, *, json_flag: bool = False) -> str:
    """Normalize `--format` / `--json` into one of: 'table', 'json', 'md', 'csv'."""
    if json_flag:
        return "json"
    if raw is None:
        return "table"
    cleaned = raw.strip().lower()
    if cleaned in {"md", "markdown"}:
        return "md"
    if cleaned in {"table", "json", "csv"}:
        return cleaned
    raise ValueError(f"Unknown format: {raw!r}. Supported formats: table, json, md, csv.")


def _ft_str(ft: FolderType | str) -> str:
    return ft.value if isinstance(ft, FolderType) else str(ft)


def format_scan_results_markdown(
    results: Sequence[ScanResult],
    *,
    sort_by: str = "size",
) -> str:
    """Render scan results as a GitHub-Flavored Markdown table + summary."""
    ordered = sort_scan_results(results, sort_by=sort_by)
    total = sum(i.size_bytes for i in ordered)
    now = datetime.now(tz=timezone.utc)
    lines = [
        "# DevSweep Scan Report",
        "",
        f"- **Folders found:** {len(ordered)}",
        f"- **Total reclaimable:** {format_size(total)}",
        "",
        "| Path | Type | Age | Size |",
        "| :--- | :--- | ---: | ---: |",
    ]
    for item in ordered:
        safe_path = str(item.path).replace("|", "\\|")
        lines.append(
            f"| `{safe_path}` | `{_ft_str(item.folder_type)}` | "
            f"{format_age(item.activity_time, now=now)} | {format_size(item.size_bytes)} |"
        )
    return "\n".join(lines)


def format_scan_results_csv(
    results: Sequence[ScanResult],
    *,
    sort_by: str = "size",
) -> str:
    """Render scan results as RFC 4180 CSV."""
    ordered = sort_scan_results(results, sort_by=sort_by)
    buf = StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["path", "folder_type", "size_bytes", "size_human", "activity_time"])
    for item in ordered:
        writer.writerow(
            [
                str(item.path),
                _ft_str(item.folder_type),
                item.size_bytes,
                format_size(item.size_bytes),
                item.activity_time.isoformat(),
            ]
        )
    return buf.getvalue().rstrip("\n")


def format_docker_results_markdown(
    resources: Sequence[DockerResource],
    *,
    protected_named_volumes: Sequence[str] = (),
) -> str:
    """Render Docker scan results as GitHub-Flavored Markdown."""
    total = sum(r.size_bytes for r in resources)
    lines = [
        "# DevSweep Docker Scan Report",
        "",
        f"- **Unused resources:** {len(resources)}",
        f"- **Total reclaimable:** {format_size(total)}",
        f"- **Protected named volumes:** {len(protected_named_volumes)}",
        "",
        "| Resource | Type | Status | Size |",
        "| :--- | :--- | :--- | ---: |",
    ]
    for item in resources:
        lines.append(
            f"| `{item.name}` | `{item.resource_type.value}` | {item.status or '-'} | {format_size(item.size_bytes)} |"
        )
    return "\n".join(lines)


def format_docker_results_csv(resources: Sequence[DockerResource]) -> str:
    """Render Docker scan results as CSV."""
    buf = StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["resource_id", "name", "resource_type", "size_bytes", "size_human", "status"])
    for item in resources:
        writer.writerow(
            [
                item.resource_id,
                item.name,
                item.resource_type.value,
                item.size_bytes,
                format_size(item.size_bytes),
                item.status,
            ]
        )
    return buf.getvalue().rstrip("\n")


def format_global_caches_markdown(items: Sequence[GlobalCacheItem]) -> str:
    """Render global developer & AI caches as Markdown."""
    total = sum(i.size_bytes for i in items)
    lines = [
        "# DevSweep Global & AI Caches Report",
        "",
        f"- **Caches found:** {len(items)}",
        f"- **Total reclaimable:** {format_size(total)}",
        "",
        "| Cache | Category | Path | Size |",
        "| :--- | :--- | :--- | ---: |",
    ]
    for item in items:
        safe_path = str(item.path).replace("|", "\\|")
        lines.append(
            f"| {item.name} | `{item.category.value}` | `{safe_path}` | {format_size(item.size_bytes)} |"
        )
    return "\n".join(lines)


def format_global_caches_csv(items: Sequence[GlobalCacheItem]) -> str:
    """Render global developer & AI caches as CSV."""
    buf = StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["cache_id", "name", "category", "path", "size_bytes", "size_human"])
    for item in items:
        writer.writerow(
            [
                item.cache_id,
                item.name,
                item.category.value,
                str(item.path),
                item.size_bytes,
                format_size(item.size_bytes),
            ]
        )
    return buf.getvalue().rstrip("\n")


def format_audit_markdown(
    *,
    project_items: Sequence[ScanResult],
    global_items: Sequence[GlobalCacheItem],
    docker_items: Sequence[DockerResource],
    docker_available: bool,
    disk_free_bytes: int | None = None,
    disk_total_bytes: int | None = None,
) -> str:
    """Render the unified disk audit X-Ray report as Markdown."""
    proj_b = sum(i.size_bytes for i in project_items)
    ai_items = [i for i in global_items if i.category == CacheCategory.AI_ML]
    pkg_items = [i for i in global_items if i.category != CacheCategory.AI_ML]
    ai_b = sum(i.size_bytes for i in ai_items)
    pkg_b = sum(i.size_bytes for i in pkg_items)
    dock_b = sum(i.size_bytes for i in docker_items)
    total_b = proj_b + ai_b + pkg_b + dock_b

    lines = [
        "# DevSweep Disk Audit Report",
        "",
        f"- **Total reclaimable:** {format_size(total_b)}",
    ]
    if disk_free_bytes is not None and disk_total_bytes is not None:
        lines.append(
            f"- **Disk free:** {format_size(disk_free_bytes)} → **{format_size(disk_free_bytes + total_b)}** / {format_size(disk_total_bytes)}"
        )
    lines.extend(
        [
            "",
            "| Category | Items | Reclaimable |",
            "| :--- | ---: | ---: |",
            f"| Project Artifacts | {len(project_items)} | {format_size(proj_b)} |",
            f"| Global Caches | {len(pkg_items)} | {format_size(pkg_b)} |",
            f"| AI / ML Caches | {len(ai_items)} | {format_size(ai_b)} |",
            f"| Docker ({'online' if docker_available else 'offline'}) | {len(docker_items)} | {format_size(dock_b)} |",
        ]
    )
    return "\n".join(lines)


def format_audit_csv(
    *,
    project_items: Sequence[ScanResult],
    global_items: Sequence[GlobalCacheItem],
    docker_items: Sequence[DockerResource],
) -> str:
    """Render unified disk audit summary buckets as CSV."""
    ai_items = [i for i in global_items if i.category == CacheCategory.AI_ML]
    pkg_items = [i for i in global_items if i.category != CacheCategory.AI_ML]
    rows = [
        ("projects", len(project_items), sum(i.size_bytes for i in project_items)),
        ("global_caches", len(pkg_items), sum(i.size_bytes for i in pkg_items)),
        ("ai_ml_caches", len(ai_items), sum(i.size_bytes for i in ai_items)),
        ("docker", len(docker_items), sum(i.size_bytes for i in docker_items)),
    ]
    buf = StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["category", "count", "reclaimable_bytes", "reclaimable_human"])
    for cat, count, size_b in rows:
        writer.writerow([cat, count, size_b, format_size(size_b)])
    return buf.getvalue().rstrip("\n")
