"""Formal Draft 2020-12 JSON Schemas for DevSweep v1.0 config and JSON outputs."""

import json

from devsweep.models import SCHEMA_VERSION

VALID_SCHEMA_TARGETS: tuple[str, ...] = (
    "config",
    "scan",
    "audit",
    "docker",
    "global",
    "stats",
    "history",
    "recommend",
)

_SCHEMAS: dict[str, dict[str, object]] = {
    "config": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "DevSweep Configuration (devsweep.toml)",
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "clean": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "trash": {"type": "boolean", "default": False},
                    "older_than": {"type": "string"},
                    "min_size": {"type": "string"},
                    "max_size": {"type": "string"},
                    "max_risk": {"type": "string", "enum": ["safe", "regenerable", "caution"]},
                    "sort": {"type": "string", "enum": ["size", "age", "path"]},
                    "max_depth": {"type": "integer", "minimum": 0},
                    "exclude": {"type": "array", "items": {"type": "string"}},
                    "exclude_types": {"type": "array", "items": {"type": "string"}},
                },
            },
            "scan": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "older_than": {"type": "string"},
                    "protect_recent": {"type": "string"},
                    "min_size": {"type": "string"},
                    "max_size": {"type": "string"},
                    "max_risk": {"type": "string", "enum": ["safe", "regenerable", "caution"]},
                    "sort": {"type": "string", "enum": ["size", "age", "path"]},
                    "max_depth": {"type": "integer", "minimum": 0},
                    "exclude": {"type": "array", "items": {"type": "string"}},
                    "exclude_types": {"type": "array", "items": {"type": "string"}},
                    "strict_markers": {"type": "boolean"},
                    "include_tracked": {"type": "boolean"},
                    "include_active_venv": {"type": "boolean"},
                    "skip_dirty": {"type": "boolean"},
                },
            },
            "docker": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "include_named_volumes": {"type": "boolean", "default": False},
                },
            },
            "custom_rules": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["name", "dirs"],
                    "properties": {
                        "name": {"type": "string", "minLength": 1},
                        "dirs": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                        "markers": {"type": "array", "items": {"type": "string"}},
                        "risk": {"type": "string", "enum": ["safe", "regenerable", "caution"]},
                    },
                },
            },
        },
    },
    "scan": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": f"DevSweep Scan JSON Output (v{SCHEMA_VERSION})",
        "type": "object",
        "required": [
            "schema_version",
            "targets",
            "count",
            "total_reclaimable_bytes",
            "total_reclaimable_human",
            "items",
        ],
        "properties": {
            "schema_version": {"type": "string", "const": SCHEMA_VERSION},
            "targets": {"type": "array", "items": {"type": "string"}},
            "count": {"type": "integer", "minimum": 0},
            "total_reclaimable_bytes": {"type": "integer", "minimum": 0},
            "total_reclaimable_human": {"type": "string"},
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": [
                        "path",
                        "folder_type",
                        "size_bytes",
                        "size_human",
                        "modified_time",
                    ],
                    "properties": {
                        "path": {"type": "string"},
                        "folder_type": {"type": "string"},
                        "size_bytes": {"type": "integer", "minimum": 0},
                        "size_human": {"type": "string"},
                        "modified_time": {"type": "string", "format": "date-time"},
                        "activity_time": {"type": "string", "format": "date-time"},
                        "marker_verified": {"type": "boolean"},
                        "risk_level": {
                            "type": "string",
                            "enum": ["safe", "regenerable", "caution", "protected"],
                        },
                        "risk_reason": {"type": "string"},
                        "in_use": {"type": "boolean"},
                        "shared_bytes": {"type": "integer", "minimum": 0},
                        "rebuild_command": {"type": ["string", "null"]},
                        "rebuild_note": {"type": "string"},
                    },
                },
            },
            "locked": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}, "reason": {"type": "string"}},
                },
            },
        },
    },
    "audit": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": f"DevSweep Audit JSON Output (v{SCHEMA_VERSION})",
        "type": "object",
        "required": [
            "schema_version",
            "total_reclaimable_bytes",
            "total_reclaimable_human",
            "categories",
        ],
        "properties": {
            "schema_version": {"type": "string", "const": SCHEMA_VERSION},
            "total_reclaimable_bytes": {"type": "integer", "minimum": 0},
            "total_reclaimable_human": {"type": "string"},
            "disk_used_bytes": {"type": ["integer", "null"]},
            "disk_free_bytes": {"type": ["integer", "null"]},
            "disk_total_bytes": {"type": ["integer", "null"]},
            "estimated_free_bytes": {"type": ["integer", "null"]},
            "protected_bytes": {"type": "integer", "minimum": 0},
            "categories": {"type": "object"},
            "risk_breakdown": {"type": "object"},
            "top_consumers": {"type": "array", "items": {"type": "object"}},
            "comparison": {"type": "object"},
            "recommendations": {"type": "object"},
        },
    },
    "docker": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": f"DevSweep Docker Scan JSON Output (v{SCHEMA_VERSION})",
        "type": "object",
        "required": [
            "schema_version",
            "count",
            "total_reclaimable_bytes",
            "total_reclaimable_human",
            "protected_named_volumes",
            "resources",
        ],
        "properties": {
            "schema_version": {"type": "string", "const": SCHEMA_VERSION},
            "count": {"type": "integer", "minimum": 0},
            "total_reclaimable_bytes": {"type": "integer", "minimum": 0},
            "total_reclaimable_human": {"type": "string"},
            "protected_named_volumes": {"type": "array", "items": {"type": "string"}},
            "resources": {"type": "array", "items": {"type": "object"}},
        },
    },
    "global": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": f"DevSweep Global Caches JSON Output (v{SCHEMA_VERSION})",
        "type": "object",
        "required": [
            "schema_version",
            "count",
            "total_reclaimable_bytes",
            "total_reclaimable_human",
            "caches",
        ],
        "properties": {
            "schema_version": {"type": "string", "const": SCHEMA_VERSION},
            "count": {"type": "integer", "minimum": 0},
            "total_reclaimable_bytes": {"type": "integer", "minimum": 0},
            "total_reclaimable_human": {"type": "string"},
            "caches": {"type": "array", "items": {"type": "object"}},
        },
    },
    "stats": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": f"DevSweep Stats JSON Output (v{SCHEMA_VERSION})",
        "type": "object",
        "required": [
            "schema_version",
            "total_sweeps",
            "total_items_cleaned",
            "total_freed_bytes",
            "total_freed_human",
        ],
        "properties": {
            "schema_version": {"type": "string", "const": SCHEMA_VERSION},
            "total_sweeps": {"type": "integer", "minimum": 0},
            "total_items_cleaned": {"type": "integer", "minimum": 0},
            "total_freed_bytes": {"type": "integer", "minimum": 0},
            "total_freed_human": {"type": "string"},
            "biggest_sweep_bytes": {"type": "integer", "minimum": 0},
            "biggest_sweep_human": {"type": "string"},
            "by_command": {"type": "object"},
        },
    },
    "history": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": f"DevSweep Cleanup History JSON Output (v{SCHEMA_VERSION})",
        "type": "object",
        "required": ["schema_version", "count", "entries"],
        "properties": {
            "schema_version": {"type": "string", "const": SCHEMA_VERSION},
            "count": {"type": "integer", "minimum": 0},
            "entries": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": [
                        "cleanup_id",
                        "timestamp",
                        "command",
                        "status",
                        "items_cleaned",
                        "freed_bytes",
                        "restorable",
                    ],
                    "properties": {
                        "cleanup_id": {"type": "string"},
                        "timestamp": {"type": "string", "format": "date-time"},
                        "command": {"type": "string"},
                        "status": {
                            "type": "string",
                            "enum": [
                                "success",
                                "partial_success",
                                "failed",
                                "nothing_to_clean",
                                "dry_run",
                            ],
                        },
                        "items_cleaned": {"type": "integer", "minimum": 0},
                        "failed_count": {"type": "integer", "minimum": 0},
                        "skipped_count": {"type": "integer", "minimum": 0},
                        "freed_bytes": {"type": "integer", "minimum": 0},
                        "used_trash": {"type": "boolean"},
                        "restorable": {"type": "boolean"},
                        "hold_id": {"type": ["string", "null"]},
                        "items": {"type": "array", "items": {"type": "object"}},
                    },
                },
            },
        },
    },
    "recommend": {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": f"DevSweep Cleanup Recommendations JSON Output (v{SCHEMA_VERSION})",
        "type": "object",
        "required": [
            "schema_version",
            "recommended_recovery_bytes",
            "total_analyzed_bytes",
            "items",
        ],
        "properties": {
            "schema_version": {"type": "string", "const": SCHEMA_VERSION},
            "recommended_recovery_bytes": {"type": "integer", "minimum": 0},
            "recommended_recovery_human": {"type": "string"},
            "total_analyzed_bytes": {"type": "integer", "minimum": 0},
            "total_analyzed_human": {"type": "string"},
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": [
                        "rank",
                        "title",
                        "category",
                        "size_bytes",
                        "risk_level",
                        "recommendation",
                        "command",
                    ],
                    "properties": {
                        "rank": {"type": "integer", "minimum": 1},
                        "title": {"type": "string"},
                        "category": {"type": "string"},
                        "item_count": {"type": "integer", "minimum": 0},
                        "size_bytes": {"type": "integer", "minimum": 0},
                        "size_human": {"type": "string"},
                        "risk_level": {
                            "type": "string",
                            "enum": ["safe", "regenerable", "caution", "protected"],
                        },
                        "recommendation": {"type": "string"},
                        "rationale": {"type": "string"},
                        "command": {"type": "string"},
                    },
                },
            },
        },
    },
}


def get_json_schema(target: str) -> str:
    """Return a formatted Draft 2020-12 JSON Schema string for `target`."""
    key = target.lower().strip()
    if key not in _SCHEMAS:
        supported = ", ".join(VALID_SCHEMA_TARGETS)
        raise ValueError(f"Unknown schema target: {target!r}. Supported: {supported}")
    return json.dumps(_SCHEMAS[key], indent=2)
