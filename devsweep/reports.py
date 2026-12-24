"""Markdown (GFM), CSV, and HTML report exporters for DevSweep."""

import csv
import html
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


def normalize_export_format(
    raw: str | None,
    *,
    json_flag: bool = False,
    allow_html: bool = False,
) -> str:
    """Normalize `--format` / `--json` into one of: 'table', 'json', 'md', 'csv' (and 'html')."""
    if json_flag:
        return "json"
    if raw is None:
        return "table"
    cleaned = raw.strip().lower()
    if cleaned in {"md", "markdown"}:
        return "md"
    allowed = {"table", "json", "csv"} | ({"html"} if allow_html else set())
    if cleaned in allowed:
        return cleaned
    supported = "table, json, md, csv, html" if allow_html else "table, json, md, csv"
    raise ValueError(f"Unknown format: {raw!r}. Supported formats: {supported}.")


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


def format_audit_html(
    *,
    project_items: Sequence[ScanResult],
    global_items: Sequence[GlobalCacheItem],
    docker_items: Sequence[DockerResource],
    docker_available: bool,
    disk_free_bytes: int | None = None,
    disk_total_bytes: int | None = None,
    top_n: int = 10,
) -> str:
    """Render a self-contained, zero-dependency HTML Disk Audit report."""
    proj_b = sum(i.size_bytes for i in project_items)
    ai_items = [i for i in global_items if i.category == CacheCategory.AI_ML]
    pkg_items = [i for i in global_items if i.category != CacheCategory.AI_ML]
    ai_b = sum(i.size_bytes for i in ai_items)
    pkg_b = sum(i.size_bytes for i in pkg_items)
    dock_b = sum(i.size_bytes for i in docker_items)
    total_b = proj_b + ai_b + pkg_b + dock_b
    generated_at = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    buckets: list[tuple[str, int, int]] = [
        ("Project Artifacts", len(project_items), proj_b),
        ("Global Caches", len(pkg_items), pkg_b),
        ("AI / ML Caches", len(ai_items), ai_b),
        (f"Docker ({'online' if docker_available else 'offline'})", len(docker_items), dock_b),
    ]

    bucket_rows: list[str] = []
    for label, count, size_b in buckets:
        pct = (size_b / total_b * 100.0) if total_b > 0 else 0.0
        bucket_rows.append(
            "<tr>"
            f"<td>{html.escape(label)}</td>"
            f"<td class='num'>{count}</td>"
            f"<td class='num'>{html.escape(format_size(size_b))}</td>"
            f"<td><div class='bar'><div class='fill' style='width:{pct:.1f}%'></div></div> {pct:.1f}%</td>"
            "</tr>"
        )

    consumers: list[tuple[str, str, int]] = []
    for p_item in project_items:
        consumers.append((str(p_item.path), _ft_str(p_item.folder_type), p_item.size_bytes))
    for g_item in global_items:
        consumers.append((g_item.name, g_item.category.value, g_item.size_bytes))
    for d_item in docker_items:
        consumers.append((d_item.name, f"docker:{d_item.resource_type.value}", d_item.size_bytes))
    consumers.sort(key=lambda row: row[2], reverse=True)

    top_rows: list[str] = []
    for name, cat, size_b in consumers[: max(1, top_n)]:
        top_rows.append(
            "<tr>"
            f"<td><code>{html.escape(name)}</code></td>"
            f"<td><span class='pill'>{html.escape(cat)}</span></td>"
            f"<td class='num'>{html.escape(format_size(size_b))}</td>"
            "</tr>"
        )
    if not top_rows:
        top_rows.append("<tr><td colspan='3' class='muted'>No reclaimable items detected.</td></tr>")

    disk_card = ""
    if disk_free_bytes is not None and disk_total_bytes is not None:
        disk_card = (
            f"<div class='card'><div class='label'>Disk Free (After Sweep)</div>"
            f"<div class='value'>{html.escape(format_size(disk_free_bytes + total_b))}</div>"
            f"<div class='sub'>Now: {html.escape(format_size(disk_free_bytes))} / "
            f"{html.escape(format_size(disk_total_bytes))}</div></div>"
        )

    return (
        "<!DOCTYPE html>\n"
        "<html lang='en'>\n"
        "<head>\n"
        "  <meta charset='utf-8' />\n"
        "  <meta name='viewport' content='width=device-width, initial-scale=1' />\n"
        "  <title>DevSweep Disk Audit Report</title>\n"
        "  <style>\n"
        "    :root { color-scheme: light dark; --bg: #0f1117; --card: #171b24; --border: #2a3140;"
        " --text: #e8ecf3; --muted: #9aa6b8; --accent: #58a6ff; }\n"
        "    @media (prefers-color-scheme: light) { :root { --bg: #f6f8fa; --card: #ffffff;"
        " --border: #d0d7de; --text: #1f2328; --muted: #59636e; --accent: #0969da; } }\n"
        "    body { font-family: system-ui, -apple-system, sans-serif; background: var(--bg);"
        " color: var(--text); margin: 0; padding: 2rem; line-height: 1.5; }\n"
        "    .wrap { max-width: 960px; margin: 0 auto; }\n"
        "    h1 { margin: 0 0 0.25rem; font-size: 1.6rem; }\n"
        "    .meta { color: var(--muted); font-size: 0.9rem; margin-bottom: 1.5rem; }\n"
        "    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));"
        " gap: 1rem; margin-bottom: 1.5rem; }\n"
        "    .card { background: var(--card); border: 1px solid var(--border); border-radius: 10px;"
        " padding: 1rem 1.25rem; }\n"
        "    .label { color: var(--muted); font-size: 0.85rem; }\n"
        "    .value { font-size: 1.5rem; font-weight: 700; margin-top: 0.25rem; }\n"
        "    .sub { color: var(--muted); font-size: 0.8rem; margin-top: 0.2rem; }\n"
        "    table { width: 100%; border-collapse: collapse; background: var(--card);"
        " border: 1px solid var(--border); border-radius: 10px; overflow: hidden; margin-bottom: 1.5rem; }\n"
        "    th, td { padding: 0.65rem 0.9rem; border-bottom: 1px solid var(--border); text-align: left; }\n"
        "    th { font-size: 0.82rem; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); }\n"
        "    .num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }\n"
        "    .bar { display: inline-block; width: 120px; height: 8px; background: var(--border);"
        " border-radius: 99px; overflow: hidden; vertical-align: middle; margin-right: 0.4rem; }\n"
        "    .fill { height: 100%; background: var(--accent); }\n"
        "    .pill { display: inline-block; padding: 0.1rem 0.45rem; border-radius: 99px;"
        " border: 1px solid var(--border); font-size: 0.8rem; color: var(--muted); }\n"
        "    code { font-size: 0.85rem; word-break: break-all; }\n"
        "    .muted { color: var(--muted); text-align: center; }\n"
        "  </style>\n"
        "</head>\n"
        "<body>\n"
        "  <div class='wrap'>\n"
        "    <h1>DevSweep Disk Audit Report</h1>\n"
        f"    <div class='meta'>Generated {html.escape(generated_at)}</div>\n"
        "    <div class='grid'>\n"
        f"      <div class='card'><div class='label'>Total Reclaimable</div>"
        f"<div class='value'>{html.escape(format_size(total_b))}</div>"
        f"<div class='sub'>{len(consumers)} cleanable item(s)</div></div>\n"
        f"      {disk_card}\n"
        "    </div>\n"
        "    <h2>Category Breakdown</h2>\n"
        "    <table><thead><tr><th>Category</th><th class='num'>Items</th>"
        "<th class='num'>Reclaimable</th><th>Share</th></tr></thead><tbody>"
        + "".join(bucket_rows)
        + "</tbody></table>\n"
        f"    <h2>Top {max(1, top_n)} Space Consumers</h2>\n"
        "    <table><thead><tr><th>Item</th><th>Category</th><th class='num'>Size</th></tr></thead><tbody>"
        + "".join(top_rows)
        + "</tbody></table>\n"
        "  </div>\n"
        "</body>\n"
        "</html>\n"
    )
