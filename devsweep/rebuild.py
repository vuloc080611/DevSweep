"""How to bring a removed artifact back: the command, and whether a lockfile pins the result."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from devsweep.models import FolderType


@dataclass(frozen=True, slots=True)
class RebuildInfo:
    """`command` is None when nothing needs to be run; `exact` means a lockfile pins the versions."""

    command: str | None
    exact: bool
    note: str


_AUTOMATIC = RebuildInfo(None, True, "recreated automatically the next time the tool runs")

_NODE_LOCKFILES: tuple[tuple[str, str], ...] = (
    ("pnpm-lock.yaml", "pnpm install --frozen-lockfile"),
    ("yarn.lock", "yarn install"),
    ("bun.lock", "bun install --frozen-lockfile"),
    ("bun.lockb", "bun install --frozen-lockfile"),
    ("package-lock.json", "npm ci"),
    ("npm-shrinkwrap.json", "npm ci"),
)
_NODE_OUTPUTS = frozenset(
    {
        FolderType.NEXT, FolderType.NUXT, FolderType.SVELTE_KIT, FolderType.ASTRO,
        FolderType.ANGULAR, FolderType.DOCUSAURUS, FolderType.STORYBOOK,
    }
)
_FIXED: dict[FolderType, str] = {
    FolderType.TERRAFORM: "terraform init",
    FolderType.PODS: "pod install",
    FolderType.ELIXIR_DEPS: "mix deps.get",
    FolderType.ELIXIR_BUILD: "mix compile",
    FolderType.DART_TOOL: "dart pub get",
    FolderType.ZIG_CACHE: "zig build",
    FolderType.ZIG_OUT: "zig build",
    FolderType.HASKELL_STACK: "stack build",
    FolderType.HASKELL_DIST: "cabal build",
    FolderType.CDK_OUT: "cdk synth",
    FolderType.AWS_SAM: "sam build",
    FolderType.SERVERLESS: "serverless package",
    FolderType.DOTNET_BIN: "dotnet build",
    FolderType.DOTNET_OBJ: "dotnet build",
    FolderType.GODOT: "open the project in Godot",
}


def _find_up(start: Path, name: str, levels: int = 4) -> bool:
    """Workspaces keep one lockfile at the top, so look a few levels up, but not past the repository."""
    current = start
    for _ in range(levels):
        if (current / name).is_file():
            return True
        if (current / ".git").exists() or current.parent == current:
            return False
        current = current.parent
    return False


def _python_environment(project: Path, name: str) -> RebuildInfo:
    for lockfile, command in (
        ("uv.lock", "uv sync"),
        ("poetry.lock", "poetry install"),
        ("pdm.lock", "pdm install"),
        ("Pipfile.lock", "pipenv sync"),
    ):
        if _find_up(project, lockfile):
            return RebuildInfo(command, True, f"pinned by {lockfile}")
    python = f"python -m venv {name}"
    if (project / "requirements.txt").is_file():
        return RebuildInfo(
            f"{python}, then pip install -r requirements.txt", False,
            "packages you installed by hand are not in requirements.txt",
        )
    if (project / "pyproject.toml").is_file():
        return RebuildInfo(
            f"{python}, then pip install -e .", False, "versions may differ: no lockfile"
        )
    return RebuildInfo(None, False, "no requirements file: nothing records what was installed")


def describe_rebuild(folder: Path, folder_type: FolderType | str) -> RebuildInfo:
    """Work out from the files next to `folder` how to recreate it."""
    project = folder.parent
    if folder_type == FolderType.NODE_MODULES:
        for lockfile, command in _NODE_LOCKFILES:
            if _find_up(project, lockfile):
                return RebuildInfo(command, True, f"pinned by {lockfile}")
        return RebuildInfo("npm install", False, "versions may differ: no lockfile")
    if folder_type == FolderType.VENV:
        return _python_environment(project, folder.name)
    if folder_type == FolderType.RUST_TARGET:
        if (project / "Cargo.toml").is_file():
            return RebuildInfo("cargo build", _find_up(project, "Cargo.lock"), "compiled from source")
        if (project / "pom.xml").is_file():
            return RebuildInfo("mvn package", True, "compiled from source")
        return RebuildInfo("sbt compile", True, "compiled from source")
    if folder_type in {FolderType.BUILD, FolderType.DIST, FolderType.OUT} or folder_type in _NODE_OUTPUTS:
        if (project / "package.json").is_file():
            return RebuildInfo("npm run build", True, "built from source")
        if any((project / g).is_file() for g in ("build.gradle", "build.gradle.kts")):
            return RebuildInfo("gradle build", True, "built from source")
        if (project / "pubspec.yaml").is_file():
            return RebuildInfo("flutter build", True, "built from source")
        if (project / "pyproject.toml").is_file() or (project / "setup.py").is_file():
            return RebuildInfo("python -m build", True, "built from source")
        return RebuildInfo("run your build again", True, "built from source")
    if isinstance(folder_type, FolderType) and folder_type in _FIXED:
        return RebuildInfo(_FIXED[folder_type], True, "recreated from project files")
    if isinstance(folder_type, FolderType) and folder_type is not FolderType.CUSTOM:
        return _AUTOMATIC
    return RebuildInfo(None, False, "custom rule: you decide how to rebuild it")
