"""Rule introspection and explainability for built-in stacks and custom rules."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from devsweep.models import CustomRule, FolderType, RiskLevel
from devsweep.rebuild import describe_rebuild
from devsweep.risk import classify_folder_risk
from devsweep.safety import find_lock_reason
from devsweep.scanner import (
    _ALWAYS_MARKER_REQUIRED,
    _CLEANABLE_FOLDER_MAP,
    _GIT_GUARD_SENSITIVE_NAMES,
    _PROJECT_MARKERS_BY_NAME,
    ARTIFACT_NAMES,
    _find_git_root,
    classify_folder,
    has_git_tracked_files,
)


@dataclass(frozen=True, slots=True)
class RuleInfo:
    """Structured explanation of a single built-in or user-defined cleanup rule."""

    name: str
    dirs: tuple[str, ...]
    markers: tuple[str, ...]
    marker_required: bool
    git_guarded: bool
    risk_level: RiskLevel
    risk_reason: str
    source: str  # "builtin" | "custom"

    def to_dict(self) -> dict[str, object]:
        """Serialize rule metadata for JSON output."""
        return {
            "name": self.name,
            "dirs": list(self.dirs),
            "markers": list(self.markers),
            "marker_required": self.marker_required,
            "git_guarded": self.git_guarded,
            "risk_level": self.risk_level.value,
            "risk_reason": self.risk_reason,
            "source": self.source,
        }


def list_active_rules(
    custom_rules: Sequence[CustomRule] = (),
    *,
    custom_only: bool = False,
) -> list[RuleInfo]:
    """Return every active built-in and/or custom directory detection rule."""
    rules: list[RuleInfo] = []

    if not custom_only:
        grouped_dirs: dict[FolderType, list[str]] = {}
        marker_req_types: set[FolderType] = set()
        markers_by_type: dict[FolderType, set[str]] = {}

        for dir_name, folder_type in _CLEANABLE_FOLDER_MAP.items():
            grouped_dirs.setdefault(folder_type, []).append(dir_name)
            for marker in _PROJECT_MARKERS_BY_NAME.get(dir_name, ()):
                markers_by_type.setdefault(folder_type, set()).add(marker)
                marker_req_types.add(folder_type)

        for dir_name, (folder_type, req_markers) in _ALWAYS_MARKER_REQUIRED.items():
            grouped_dirs.setdefault(folder_type, []).append(dir_name)
            marker_req_types.add(folder_type)
            for marker in req_markers:
                markers_by_type.setdefault(folder_type, set()).add(marker)

        for folder_type, dir_names in grouped_dirs.items():
            unique_dirs = tuple(dict.fromkeys(dir_names))
            markers = tuple(sorted(markers_by_type.get(folder_type, set())))
            git_guarded = any(d in _GIT_GUARD_SENSITIVE_NAMES for d in unique_dirs)
            assessment = classify_folder_risk(folder_type, marker_verified=True)
            rules.append(
                RuleInfo(
                    name=folder_type.value,
                    dirs=unique_dirs,
                    markers=markers,
                    marker_required=folder_type in marker_req_types,
                    git_guarded=git_guarded,
                    risk_level=assessment.level,
                    risk_reason=assessment.reason,
                    source="builtin",
                )
            )

    for custom in custom_rules:
        assessment = classify_folder_risk(
            FolderType.CUSTOM,
            marker_verified=bool(custom.markers),
            custom_rules=(custom,),
            folder_name=custom.dirs[0] if custom.dirs else None,
        )
        rules.append(
            RuleInfo(
                name=custom.name,
                dirs=custom.dirs,
                markers=custom.markers,
                marker_required=bool(custom.markers),
                git_guarded=False,
                risk_level=assessment.level,
                risk_reason=assessment.reason,
                source="custom",
            )
        )

    return rules


def explain_directory_rule(
    dir_name: str,
    *,
    custom_rules: Sequence[CustomRule] = (),
) -> RuleInfo | None:
    """Return the active rule explaining why `dir_name` would be matched, or None."""
    target = dir_name.strip()
    if not target:
        return None

    # Built-in exact matches first (matching scanner precedence).
    for rule in list_active_rules(custom_rules=custom_rules, custom_only=False):
        if target in rule.dirs:
            return rule

    # Special marker-verified Python virtualenv `.env` directory case.
    if target == ".env":
        assessment = classify_folder_risk(FolderType.VENV, marker_verified=True)
        return RuleInfo(
            name=FolderType.VENV.value,
            dirs=(".env",),
            markers=("pyvenv.cfg",),
            marker_required=True,
            git_guarded=False,
            risk_level=assessment.level,
            risk_reason=(
                "Only matched when `.env` is a directory containing `pyvenv.cfg` "
                "(never touches `.env` secret files)."
            ),
            source="builtin",
        )

    return None


@dataclass(frozen=True, slots=True)
class PathVerdict:
    """What DevSweep would do with one real folder, and why."""

    path: str
    cleanable: bool
    headline: str
    details: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        """Serialize for JSON output."""
        return {**asdict(self), "details": list(self.details)}


def explain_path(path: Path, *, custom_rules: Sequence[CustomRule] = ()) -> PathVerdict:
    """Run the same checks as `scan` on one folder and put the answer in words."""

    def refuse(reason: str, *details: str) -> PathVerdict:
        return PathVerdict(str(path), False, f"Not cleaned: {reason}", details)

    if not path.is_dir():
        return refuse("there is no folder at this path")
    folder_type = classify_folder(path, custom_rules=custom_rules)
    if folder_type is None:
        markers = _PROJECT_MARKERS_BY_NAME.get(path.name) or _ALWAYS_MARKER_REQUIRED.get(
            path.name, (None, ())
        )[1]
        if markers:
            return refuse(
                f"no project file next to this '{path.name}' folder, so it may be your own data",
                f"Looked for: {', '.join(markers)}",
            )
        return refuse(f"no rule matches the name '{path.name}'")

    git_root = _find_git_root(path, {})
    is_builtin = isinstance(folder_type, FolderType)
    if is_builtin:
        lock_reason = find_lock_reason(path, git_root=git_root, artifact_names=ARTIFACT_NAMES)
        if lock_reason is not None:
            return refuse(lock_reason)
    if (
        path.name in _GIT_GUARD_SENSITIVE_NAMES
        and git_root is not None
        and has_git_tracked_files(path)
    ):
        return refuse("Git tracks files inside it")

    risk = classify_folder_risk(folder_type, custom_rules=custom_rules, folder_name=path.name)
    label = folder_type.value if isinstance(folder_type, FolderType) else folder_type
    rebuild = describe_rebuild(path, folder_type)
    return PathVerdict(
        str(path),
        True,
        f"Can be cleaned: recognised as {label}, risk {risk.level.value}",
        (risk.reason, f"To get it back: {rebuild.command or rebuild.note}"),
    )
