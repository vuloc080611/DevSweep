"""Environment, safety, and dependency health checks for `devsweep doctor`."""

import platform
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from devsweep.caches import check_ollama_available
from devsweep.config import get_user_config_path, validate_config_file
from devsweep.docker import check_docker_available
from devsweep.errors import ConfigValidationError
from devsweep.scanner import get_active_venv_paths
from devsweep.stats import get_history_path


@dataclass(slots=True)
class DoctorCheck:
    """Single diagnostic check item for `devsweep doctor`."""

    name: str
    status: str  # "ok" | "warn" | "info"
    detail: str


def _check_windows_long_paths() -> DoctorCheck | None:
    """Inspect Windows HKLM LongPathsEnabled registry setting (read-only)."""
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\FileSystem",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "LongPathsEnabled")
            if int(val) == 1:
                return DoctorCheck("Windows Long Paths", "ok", "Enabled (LongPathsEnabled=1)")
            return DoctorCheck(
                "Windows Long Paths",
                "warn",
                "Disabled in registry (DevSweep still uses \\\\?\\ prefix for safety)",
            )
    except OSError:
        return DoctorCheck("Windows Long Paths", "info", "Unable to query registry (\\\\?\\ fallback active)")


def run_doctor_checks(cwd: Path | None = None) -> list[DoctorCheck]:
    """Run non-destructive environment & safety readiness diagnostics."""
    checks: list[DoctorCheck] = [
        DoctorCheck(
            "Python & OS",
            "ok",
            f"Python {platform.python_version()} on {platform.system()} {platform.release()}",
        ),
        DoctorCheck("Trash / Recycle Bin", "ok", "send2trash available (--trash supported)"),
    ]

    win_lp = _check_windows_long_paths()
    if win_lp is not None:
        checks.append(win_lp)

    git_bin = shutil.which("git")
    if git_bin:
        checks.append(DoctorCheck("Git Guard", "ok", f"git found ({git_bin})"))
    else:
        checks.append(
            DoctorCheck("Git Guard", "warn", "git not on PATH (git-tracked folder guard inactive)")
        )

    active_venvs = get_active_venv_paths()
    if active_venvs:
        checks.append(
            DoctorCheck(
                "Active Venv Guard",
                "ok",
                f"Protecting {len(active_venvs)} active env(s): {active_venvs[0]}",
            )
        )
    else:
        checks.append(DoctorCheck("Active Venv Guard", "info", "No active virtualenv detected"))

    docker_ok, docker_reason = check_docker_available(timeout=3)
    checks.append(
        DoctorCheck(
            "Docker Engine",
            "ok" if docker_ok else "info",
            "Reachable" if docker_ok else (docker_reason or "Unavailable"),
        )
    )

    ollama_ok, ollama_reason = check_ollama_available(timeout=3)
    checks.append(
        DoctorCheck(
            "Ollama CLI",
            "ok" if ollama_ok else "info",
            "Reachable (`devsweep global ollama` ready)"
            if ollama_ok
            else (ollama_reason or "Not installed"),
        )
    )

    active_cwd = (cwd or Path.cwd()).expanduser().resolve()
    cfg_candidates = [active_cwd / "devsweep.toml", get_user_config_path()]
    found_cfg = next((p for p in cfg_candidates if p.is_file()), None)
    if found_cfg is None:
        checks.append(
            DoctorCheck("Configuration", "info", "Using built-in defaults (run `devsweep config init`)")
        )
    else:
        try:
            cfg = validate_config_file(found_cfg)
            rules_note = f", {len(cfg.custom_rules)} custom rule(s)" if cfg.custom_rules else ""
            checks.append(DoctorCheck("Configuration", "ok", f"Valid ({found_cfg}{rules_note})"))
        except ConfigValidationError as exc:
            checks.append(DoctorCheck("Configuration", "warn", f"{exc.message}: {'; '.join(exc.errors)}"))

    hist_path = get_history_path()
    checks.append(
        DoctorCheck(
            "Stats History",
            "ok" if hist_path.is_file() else "info",
            str(hist_path) if hist_path.is_file() else f"Not yet created ({hist_path})",
        )
    )

    return checks
