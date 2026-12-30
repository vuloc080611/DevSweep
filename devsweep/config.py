"""Configuration file loader and strict validator for `devsweep.toml`."""

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from devsweep.errors import ConfigValidationError
from devsweep.models import CustomRule, RiskLevel
from devsweep.risk import parse_risk_level
from devsweep.utils import parse_duration, parse_size

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

_KNOWN_TOP_SECTIONS = frozenset({"clean", "scan", "docker", "custom_rules"})
_KNOWN_CLEAN_KEYS = frozenset(
    {
        "trash",
        "older_than",
        "min_size",
        "max_size",
        "max_risk",
        "sort",
        "max_depth",
        "exclude",
        "exclude_types",
    }
)
_KNOWN_SCAN_KEYS = frozenset(
    {
        "older_than",
        "min_size",
        "max_size",
        "max_risk",
        "sort",
        "max_depth",
        "exclude",
        "exclude_types",
        "strict_markers",
        "include_tracked",
        "include_active_venv",
        "skip_dirty",
        "protect_recent",
    }
)
_KNOWN_DOCKER_KEYS = frozenset({"include_named_volumes"})
_VALID_SORTS = frozenset({"size", "age", "path"})


@dataclass(slots=True)
class DevSweepConfig:
    """User or workspace default configuration loaded from `devsweep.toml`."""

    trash: bool = False
    older_than: str | None = None
    min_size: str | None = None
    max_size: str | None = None
    max_risk: str | None = None
    sort: str = "size"
    max_depth: int | None = None
    exclude: list[str] = field(default_factory=list)
    exclude_types: list[str] = field(default_factory=list)
    strict_markers: bool = True
    include_tracked: bool = False
    include_active_venv: bool = False
    skip_dirty: bool = False
    protect_recent: str | None = None
    include_named_volumes: bool = False
    custom_rules: list[CustomRule] = field(default_factory=list)
    source_path: Path | None = None


def get_user_config_path() -> Path:
    """Return the user-level config path (`~/.config/devsweep/config.toml` or APPDATA)."""
    override = os.environ.get("DEVSWEEP_CONFIG")
    if override:
        return Path(override).expanduser()
    if os.name == "nt" or sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / "devsweep" / "config.toml"
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg_config).expanduser() if xdg_config else (Path.home() / ".config")
    return base / "devsweep" / "config.toml"


def _parse_and_validate_dict(
    data: dict[str, Any],
    source: Path,
) -> tuple[DevSweepConfig, list[str]]:
    """Parse TOML dict into DevSweepConfig and collect any schema validation errors."""
    cfg = DevSweepConfig(source_path=source)
    errors: list[str] = []

    for key in data:
        if key not in _KNOWN_TOP_SECTIONS:
            errors.append(f"Unknown top-level section '{key}'.")

    clean_sec = data.get("clean", {})
    scan_sec = data.get("scan", {})
    docker_sec = data.get("docker", {})

    if not isinstance(clean_sec, dict):
        errors.append("Section [clean] must be a TOML table.")
        clean_sec = {}
    else:
        for k in clean_sec:
            if k not in _KNOWN_CLEAN_KEYS:
                errors.append(f"Unknown key 'clean.{k}'.")

    if not isinstance(scan_sec, dict):
        errors.append("Section [scan] must be a TOML table.")
        scan_sec = {}
    else:
        for k in scan_sec:
            if k not in _KNOWN_SCAN_KEYS:
                errors.append(f"Unknown key 'scan.{k}'.")

    if not isinstance(docker_sec, dict):
        errors.append("Section [docker] must be a TOML table.")
        docker_sec = {}
    else:
        for k in docker_sec:
            if k not in _KNOWN_DOCKER_KEYS:
                errors.append(f"Unknown key 'docker.{k}'.")

    if "trash" in clean_sec:
        if isinstance(clean_sec["trash"], bool):
            cfg.trash = clean_sec["trash"]
        else:
            errors.append("'clean.trash' must be a boolean (true or false).")

    def _read_duration(sec_key: str, raw_val: Any) -> str | None:
        if raw_val is None:
            return None
        if not isinstance(raw_val, str) or not raw_val.strip():
            errors.append(f"'{sec_key}' must be a non-empty duration string (e.g. '30d').")
            return None
        cleaned = raw_val.strip()
        try:
            parse_duration(cleaned)
        except ValueError as exc:
            errors.append(f"Invalid '{sec_key}': {exc}")
            return None
        return cleaned

    def _read_size(sec_key: str, raw_val: Any) -> str | None:
        if raw_val is None:
            return None
        if not isinstance(raw_val, str) or not raw_val.strip():
            errors.append(f"'{sec_key}' must be a non-empty size string (e.g. '10MB').")
            return None
        cleaned = raw_val.strip()
        try:
            parse_size(cleaned)
        except ValueError as exc:
            errors.append(f"Invalid '{sec_key}': {exc}")
            return None
        return cleaned

    if "older_than" in scan_sec or "older_than" in clean_sec:
        older = scan_sec.get("older_than", clean_sec.get("older_than"))
        cfg.older_than = _read_duration("scan.older_than", older)

    if "protect_recent" in scan_sec:
        cfg.protect_recent = _read_duration("scan.protect_recent", scan_sec["protect_recent"])

    if "min_size" in scan_sec or "min_size" in clean_sec:
        min_s = scan_sec.get("min_size", clean_sec.get("min_size"))
        cfg.min_size = _read_size("scan.min_size", min_s)

    if "max_size" in scan_sec or "max_size" in clean_sec:
        max_s = scan_sec.get("max_size", clean_sec.get("max_size"))
        cfg.max_size = _read_size("scan.max_size", max_s)

    if cfg.min_size and cfg.max_size and parse_size(cfg.min_size) > parse_size(cfg.max_size):
        errors.append("'min_size' cannot be greater than 'max_size'.")

    if "sort" in scan_sec or "sort" in clean_sec:
        sort_val = scan_sec.get("sort", clean_sec.get("sort"))
        if isinstance(sort_val, str) and sort_val.strip().lower() in _VALID_SORTS:
            cfg.sort = sort_val.strip().lower()
        else:
            errors.append("'sort' must be one of: 'size', 'age', 'path'.")

    if "max_depth" in scan_sec or "max_depth" in clean_sec:
        depth_val = scan_sec.get("max_depth", clean_sec.get("max_depth"))
        if isinstance(depth_val, int) and not isinstance(depth_val, bool) and depth_val >= 0:
            cfg.max_depth = depth_val
        else:
            errors.append("'max_depth' must be a non-negative integer.")

    if "exclude" in scan_sec or "exclude" in clean_sec:
        raw_excludes = scan_sec.get("exclude", clean_sec.get("exclude"))
        if isinstance(raw_excludes, list) and all(isinstance(x, str) for x in raw_excludes):
            cfg.exclude = [x.strip() for x in raw_excludes if x.strip()]
        else:
            errors.append("'exclude' must be a list of strings.")

    if "exclude_types" in scan_sec or "exclude_types" in clean_sec:
        raw_ex_types = scan_sec.get("exclude_types", clean_sec.get("exclude_types"))
        if isinstance(raw_ex_types, list) and all(isinstance(x, str) for x in raw_ex_types):
            cfg.exclude_types = [x.strip() for x in raw_ex_types if x.strip()]
        else:
            errors.append("'exclude_types' must be a list of folder type strings.")

    for bool_key, attr_name in (
        ("strict_markers", "strict_markers"),
        ("include_tracked", "include_tracked"),
        ("include_active_venv", "include_active_venv"),
        ("skip_dirty", "skip_dirty"),
    ):
        if bool_key in scan_sec:
            val = scan_sec[bool_key]
            if isinstance(val, bool):
                setattr(cfg, attr_name, val)
            else:
                errors.append(f"'scan.{bool_key}' must be a boolean.")

    if "include_named_volumes" in docker_sec:
        val = docker_sec["include_named_volumes"]
        if isinstance(val, bool):
            cfg.include_named_volumes = val
        else:
            errors.append("'docker.include_named_volumes' must be a boolean.")

    if "max_risk" in scan_sec or "max_risk" in clean_sec:
        raw_max_risk = scan_sec.get("max_risk", clean_sec.get("max_risk"))
        if raw_max_risk is not None:
            if not isinstance(raw_max_risk, str) or not raw_max_risk.strip():
                errors.append("'max_risk' must be one of: safe, regenerable, caution.")
            else:
                try:
                    cfg.max_risk = parse_risk_level(raw_max_risk).value
                except ValueError as exc:
                    errors.append(f"Invalid 'max_risk': {exc}")

    if "custom_rules" in data:
        raw_rules = data["custom_rules"]
        if not isinstance(raw_rules, list):
            errors.append("'custom_rules' must be an array of tables ([[custom_rules]]).")
        else:
            for idx, entry in enumerate(raw_rules, start=1):
                if not isinstance(entry, dict):
                    errors.append(f"custom_rules[{idx}] must be a table.")
                    continue
                for rk in entry:
                    if rk not in {"name", "dirs", "markers", "risk"}:
                        errors.append(f"Unknown key 'custom_rules[{idx}].{rk}'.")
                r_name = entry.get("name")
                r_dirs = entry.get("dirs")
                r_markers = entry.get("markers", [])
                r_risk_raw = entry.get("risk")
                r_risk = RiskLevel.REGENERABLE
                if r_risk_raw is not None:
                    if not isinstance(r_risk_raw, str):
                        errors.append(f"custom_rules[{idx}].risk must be a string (safe, regenerable, caution).")
                        continue
                    try:
                        r_risk = parse_risk_level(r_risk_raw)
                    except ValueError as exc:
                        errors.append(f"custom_rules[{idx}].risk: {exc}")
                        continue
                if not isinstance(r_name, str) or not r_name.strip():
                    errors.append(f"custom_rules[{idx}].name must be a non-empty string.")
                    continue
                if (
                    not isinstance(r_dirs, list)
                    or not r_dirs
                    or not all(isinstance(d, str) and d.strip() for d in r_dirs)
                ):
                    errors.append(f"custom_rules[{idx}].dirs must be a non-empty list of strings.")
                    continue
                if not isinstance(r_markers, list) or not all(
                    isinstance(m, str) and m.strip() for m in r_markers
                ):
                    errors.append(f"custom_rules[{idx}].markers must be a list of strings.")
                    continue
                cfg.custom_rules.append(
                    CustomRule(
                        name=r_name.strip(),
                        dirs=tuple(d.strip() for d in r_dirs),
                        markers=tuple(m.strip() for m in r_markers),
                        risk=r_risk,
                    )
                )

    return cfg, errors


DEFAULT_CONFIG_TEMPLATE = """# DevSweep configuration file (devsweep.toml)
# CLI flags always override values set here.

[clean]
# false: DevSweep's holding area (`devsweep undo`). true: the OS Trash.
trash = false

[scan]
older_than = "30d"
min_size = "10MB"
sort = "size"
strict_markers = true
include_tracked = false
include_active_venv = false
skip_dirty = false
exclude = ["vendor", "*archive*"]
exclude_types = []

[docker]
include_named_volumes = false

# Optional custom artifact rules:
# [[custom_rules]]
# name = "company_cache"
# dirs = [".corp-build", ".local-artifacts"]
# markers = ["corp.toml"]
"""


def write_default_config(target: Path, *, force: bool = False) -> Path:
    """Write a starter `devsweep.toml` template to `target`."""
    resolved = target.expanduser()
    if resolved.exists() and not force:
        raise FileExistsError(f"Config file already exists: {resolved}")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(DEFAULT_CONFIG_TEMPLATE, encoding="utf-8")
    return resolved


def validate_config_file(path: Path) -> DevSweepConfig:
    """Load and strictly validate a `devsweep.toml` file, raising ConfigValidationError on issues."""
    resolved = path.expanduser()
    if not resolved.exists():
        raise ConfigValidationError(
            f"Config file does not exist: {path}",
            hint="Run `devsweep config init` to create a starter devsweep.toml.",
        )
    if resolved.is_dir():
        raise ConfigValidationError(
            f"Config path is a directory, not a file: {path}",
            hint="Pass a TOML file path such as ./devsweep.toml.",
        )

    try:
        raw = tomllib.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigValidationError(
            f"Invalid TOML syntax in {resolved}: {exc}",
            hint="Fix the TOML syntax error and re-run `devsweep config validate`.",
        ) from exc

    if not isinstance(raw, dict):
        raise ConfigValidationError(f"Config root in {resolved} must be a TOML table.")

    cfg, errors = _parse_and_validate_dict(raw, resolved)
    if errors:
        raise ConfigValidationError(
            f"Config validation failed in {resolved} ({len(errors)} issue(s))",
            errors=errors,
            hint="Run `devsweep schema --target config` to inspect the valid configuration schema.",
        )
    return cfg


def load_config(cwd: Path | None = None, *, strict: bool = False) -> DevSweepConfig:
    """Load `devsweep.toml` from cwd if present, else user config, else built-in defaults."""
    active_cwd = (cwd or Path.cwd()).expanduser().resolve()
    candidates = [active_cwd / "devsweep.toml", get_user_config_path()]

    for path in candidates:
        if not path.is_file():
            continue
        if strict:
            return validate_config_file(path)
        try:
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg, _ = _parse_and_validate_dict(raw, path)
                return cfg
        except (OSError, ValueError):
            continue

    return DevSweepConfig()
