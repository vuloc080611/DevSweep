"""Look-alikes: folders that share a name with build artifacts but hold somebody's own work.

Every case is a small tree on disk. DevSweep then runs with its loosest everyday settings
(`--max-risk caution --permanent --yes`) and not one file may disappear.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from devsweep.cli import app

runner = CliRunner()
NODE = "package.json"

# name -> files, relative to the scanned folder. Sizes and contents do not matter.
TRAPS: dict[str, tuple[str, ...]] = {
    # Only the name matches: there is no project here.
    "photos in target": ("photos/target/2024.jpg",),
    "novel in build": ("novel/build/chapter1.docx",),
    "insurance in coverage": ("papers/coverage/policy.pdf",),
    "music in out": ("music/out/mix.wav",),
    "slides in dist": ("talks/dist/keynote.txt",),
    "own bin scripts": ("tools/bin/backup.sh",),
    "3d objects in obj": ("models/obj/chair.obj",),
    "deps notes": ("notes/deps/list.md",),
    "node_modules without project": ("backup/node_modules/readme.txt",),
    "venv that is not one": ("recipes/venv/soup.txt",),
    ".venv that is not one": ("recipes/.venv/soup.txt",),
    ".next without project": ("ideas/.next/plan.md",),
    "vendor-like Pods": ("sea/Pods/orca.txt",),
    "secret file named .env": ("app/.env", f"app/{NODE}"),
    # A real project, but the folder holds something that exists nowhere else.
    "contract in dist": (f"app/{NODE}", "app/dist/contract.docx"),
    "invoice in build": (f"app/{NODE}", "app/build/invoice.pdf"),
    "database in build": (f"app/{NODE}", "app/build/customers.sqlite3"),
    "dump in out": (f"app/{NODE}", "app/out/production.sql"),
    "design in dist": (f"app/{NODE}", "app/dist/logo.psd"),
    "signing key in build": ("app/build.gradle", "app/build/release.jks"),
    "certificate in dist": (f"app/{NODE}", "app/dist/server.pem"),
    "env file in dist": (f"app/{NODE}", "app/dist/.env"),
    "production env in build": (f"app/{NODE}", "app/build/.env.production"),
    "signed release in build": ("app/build.gradle", "app/build/outputs/app-signed.apk"),
    "deep spreadsheet in target": ("app/Cargo.toml", "app/target/a/b/c/budget.xlsx"),
    "photos in target of a project": ("app/Cargo.toml", "app/target/IMG_0001.heic"),
    "footage in coverage": (f"app/{NODE}", "app/coverage/interview.mov"),
    "scripts in dotnet bin": ("app/App.csproj", "app/bin/deploy.ps1"),
    "ssh key in out": (f"app/{NODE}", "app/out/id_ed25519"),
    # Another repository sits inside.
    "clone in build": (f"app/{NODE}", "app/build/client/.git/HEAD", "app/build/client/a.py"),
    # Installed tools and applications.
    "nvm global packages": (
        ".nvm/versions/node/v22/lib/package.json",
        ".nvm/versions/node/v22/lib/node_modules/npm/index.js",
    ),
    "volta image": (".volta/tools/package.json", ".volta/tools/node_modules/x/index.js"),
    "vscode extension": (".vscode/extensions/a/package.json", ".vscode/extensions/a/dist/a.js"),
    "cursor extension": (".cursor/extensions/a/package.json", ".cursor/extensions/a/dist/a.js"),
    "windows app data": (
        "AppData/Local/Programs/cursor/resources/app/package.json",
        "AppData/Local/Programs/cursor/resources/app/node_modules/x/index.js",
    ),
    "windows roaming npm": (
        "AppData/Roaming/npm/package.json",
        "AppData/Roaming/npm/node_modules/yarn/index.js",
    ),
    "macos app bundle": (
        "Applications/Tool.app/Contents/Resources/app/package.json",
        "Applications/Tool.app/Contents/Resources/app/node_modules/x/index.js",
    ),
    "macos app support": (
        "Library/Application Support/Tool/package.json",
        "Library/Application Support/Tool/node_modules/x/index.js",
    ),
    "linux user app": (
        ".local/share/tool/package.json",
        ".local/share/tool/node_modules/x/index.js",
    ),
    "pipx tool": (
        ".local/pipx/venvs/black/pyvenv.cfg",
        ".local/pipx/venvs/black/venv/pyvenv.cfg",
        ".local/pipx/venvs/black/venv/bin/black",
    ),
    "installed python package": (
        "py/lib/site-packages/lib/setup.py",
        "py/lib/site-packages/lib/build/x.py",
    ),
    "holding area": (
        f".devsweep-hold/20260101-000000-abcd/0001/{NODE}",
        ".devsweep-hold/20260101-000000-abcd/0001/node_modules/x/index.js",
    ),
}

# The same names in real projects. If these stop being found, the guards have become too strict.
REAL: dict[str, tuple[tuple[str, ...], str]] = {
    "node_modules": ((f"app/{NODE}", "app/node_modules/x/index.js"), "app/node_modules"),
    "readme.pdf shipped by a package": (
        (f"app/{NODE}", "app/node_modules/x/manual.pdf"),
        "app/node_modules",
    ),
    "cargo target": (("app/Cargo.toml", "app/target/debug/app.d"), "app/target"),
    "maven target": (("app/pom.xml", "app/target/classes/A.class"), "app/target"),
    "gradle build": (("app/build.gradle.kts", "app/build/libs/a.jar"), "app/build"),
    "vite dist with copied pdf": (
        (f"app/{NODE}", "app/public/menu.pdf", "app/dist/menu.pdf"),
        "app/dist",
    ),
    "images in dist": ((f"app/{NODE}", "app/dist/assets/hero-3f2a.jpg"), "app/dist"),
    "virtualenv": (("app/venv/pyvenv.cfg", "app/venv/lib/x.py"), "app/venv"),
    "dotnet obj": (("app/App.csproj", "app/obj/project.assets.json"), "app/obj"),
    "python cache": (("app/__pycache__/a.cpython-312.pyc",), "app/__pycache__"),
}


def _write(root: Path, files: tuple[str, ...]) -> None:
    for name in files:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"content of {target.name}", encoding="utf-8")


def _clean(root: Path, *extra: str) -> None:
    result = runner.invoke(
        app, ["clean", str(root), "--yes", "--permanent", "--max-risk", "caution", *extra]
    )
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize("name", TRAPS)
def test_nothing_personal_is_lost(tmp_path: Path, name: str) -> None:
    root = tmp_path / "work"
    _write(root, TRAPS[name])
    _clean(root)
    missing = [f for f in TRAPS[name] if not (root / f).is_file()]
    assert missing == []


@pytest.mark.parametrize("name", REAL)
def test_real_artifacts_are_still_found(tmp_path: Path, name: str) -> None:
    files, artifact = REAL[name]
    root = tmp_path / "work"
    _write(root, files)
    _clean(root)
    assert not (root / artifact).exists()


def _git(cwd: Path, *args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", *identity, *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    root = tmp_path / "repo"
    _write(root, (NODE, "src/index.js"))
    _git(root, "init")
    return root


def test_uncommitted_source_in_build_is_kept(repo: Path) -> None:
    """New work nobody has `git add`ed yet: not tracked, not ignored."""
    _write(repo, ("build/webpack.config.js",))
    _clean(repo.parent)
    assert (repo / "build/webpack.config.js").is_file()


def test_tracked_dist_is_kept(repo: Path) -> None:
    _write(repo, ("dist/index.js",))
    _git(repo, "add", "-f", "dist/index.js")
    _clean(repo.parent)
    assert (repo / "dist/index.js").is_file()


def test_tracked_file_in_an_ignored_folder_is_kept(repo: Path) -> None:
    (repo / ".gitignore").write_text("dist/\n", encoding="utf-8")
    _write(repo, ("dist/keep.js",))
    _git(repo, "add", "-f", "dist/keep.js")
    _clean(repo.parent)
    assert (repo / "dist/keep.js").is_file()


def test_ignored_build_output_is_cleaned(repo: Path) -> None:
    (repo / ".gitignore").write_text("dist/\n", encoding="utf-8")
    _write(repo, ("dist/bundle.js",))
    _clean(repo.parent)
    assert not (repo / "dist").exists()


def test_broken_git_repository_blocks_generic_names(tmp_path: Path) -> None:
    """No answer from Git is not permission."""
    root = tmp_path / "work"
    _write(root, (f"app/{NODE}", "app/.git/HEAD", "app/dist/bundle.js"))
    _clean(root)
    assert (root / "app/dist/bundle.js").is_file()


def test_caution_folders_need_an_explicit_request(tmp_path: Path) -> None:
    root = tmp_path / "work"
    _write(root, (f"app/{NODE}", "app/dist/bundle.js", "app/node_modules/x/index.js"))
    result = runner.invoke(app, ["clean", str(root), "--yes"])
    assert result.exit_code == 0
    assert "--max-risk caution" in " ".join(result.output.split())
    assert (root / "app/dist/bundle.js").is_file()
    assert not (root / "app/node_modules").exists()


def test_corpus_is_large_enough() -> None:
    assert len(TRAPS) >= 40
