"""Configuration file loader for `devsweep.toml` and user-level config."""

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib


@dataclass(slots=True)
class DevSweepConfig:
    """User or workspace default configuration loaded from `devsweep.toml`."""

    trash: bool = False
    older_than: str | None = None
    min_size: str | None = None
    sort: str = "size"
    max_depth: int | None = None
    exclude: list[str] = field(default_factory=list)
    strict_markers: bool = False
    include_tracked: bool = False
    include_named_volumes: bool = False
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


def _parse_toml_dict(data: dict[str, Any], source: Path) -> DevSweepConfig:
    """Extract typed DevSweepConfig fields from parsed TOML data."""
    cfg = DevSweepConfig(source_path=source)

    clean_sec = data.get("clean", {})
    scan_sec = data.get("scan", {})
    docker_sec = data.get("docker", {})

    if not isinstance(clean_sec, dict):
        clean_sec = {}
    if not isinstance(scan_sec, dict):
        scan_sec = {}
    if not isinstance(docker_sec, dict):
        docker_sec = {}

    if isinstance(clean_sec.get("trash"), bool):
        cfg.trash = clean_sec["trash"]

    older = scan_sec.get("older_than", clean_sec.get("older_than"))
    if isinstance(older, str) and older.strip():
        cfg.older_than = older.strip()

    min_size = scan_sec.get("min_size", clean_sec.get("min_size"))
    if isinstance(min_size, str) and min_size.strip():
        cfg.min_size = min_size.strip()

    sort_val = scan_sec.get("sort", clean_sec.get("sort"))
    if isinstance(sort_val, str) and sort_val.strip().lower() in {"size", "age", "path"}:
        cfg.sort = sort_val.strip().lower()

    depth_val = scan_sec.get("max_depth", clean_sec.get("max_depth"))
    if isinstance(depth_val, int) and not isinstance(depth_val, bool) and depth_val >= 0:
        cfg.max_depth = depth_val

    raw_excludes = scan_sec.get("exclude", clean_sec.get("exclude", []))
    if isinstance(raw_excludes, list):
        cfg.exclude = [str(item) for item in raw_excludes if isinstance(item, str) and item.strip()]

    if isinstance(scan_sec.get("strict_markers"), bool):
        cfg.strict_markers = scan_sec["strict_markers"]
    if isinstance(scan_sec.get("include_tracked"), bool):
        cfg.include_tracked = scan_sec["include_tracked"]
    if isinstance(docker_sec.get("include_named_volumes"), bool):
        cfg.include_named_volumes = docker_sec["include_named_volumes"]

    return cfg


DEFAULT_CONFIG_TEMPLATE = """# DevSweep configuration file (devsweep.toml)
# CLI flags always override values set here.

[clean]
trash = true

[scan]
older_than = "30d"
min_size = "10MB"
sort = "size"
strict_markers = false
include_tracked = false
exclude = ["vendor", "*archive*"]

[docker]
include_named_volumes = false
"""


def write_default_config(target: Path, *, force: bool = False) -> Path:
    """Write a starter `devsweep.toml` template to `target`."""
    resolved = target.expanduser()
    if resolved.exists() and not force:
        raise FileExistsError(f"Config file already exists: {resolved}")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(DEFAULT_CONFIG_TEMPLATE, encoding="utf-8")
    return resolved


def load_config(cwd: Path | None = None) -> DevSweepConfig:
    """Load `devsweep.toml` from cwd if present, else fallback to user config, else defaults."""
    active_cwd = (cwd or Path.cwd()).expanduser().resolve()
    candidates = [active_cwd / "devsweep.toml", get_user_config_path()]

    for path in candidates:
        try:
            if path.is_file():
                raw = tomllib.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return _parse_toml_dict(raw, path)
        except (OSError, ValueError):
            continue

    return DevSweepConfig()
