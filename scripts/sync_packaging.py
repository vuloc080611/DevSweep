"""Point the Scoop manifest and the Homebrew formula at a release that is on PyPI.

Usage:
    python scripts/sync_packaging.py --version 2.0.0

Hashes come from PyPI, so run this after the release is published. Homebrew installs without
network access, which is why the formula also pins every runtime dependency.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

PACKAGE = "devsweep-cli"
REPO = Path(__file__).resolve().parent.parent
SCOOP = REPO / "bucket" / "devsweep.json"
FORMULA = REPO / "Formula" / "devsweep.rb"


def fetch_release(package: str, version: str) -> dict[str, tuple[str, str]]:
    """Return {"sdist": (url, sha256), "bdist_wheel": (url, sha256)} for one release."""
    request = urllib.request.Request(
        f"https://pypi.org/pypi/{package}/{version}/json",
        headers={"User-Agent": "DevSweep-Packaging-Sync"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        data: dict[str, Any] = json.loads(response.read())
    return {
        str(item["packagetype"]): (str(item["url"]), str(item["digests"]["sha256"]))
        for item in data["urls"]
    }


def resolve_dependencies(version: str) -> list[tuple[str, str]]:
    """Ask pip which dependency versions this release installs today."""
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / "report.json"
        subprocess.run(
            [
                sys.executable, "-m", "pip", "install", "--quiet", "--dry-run",
                "--ignore-installed", "--report", str(report), f"{PACKAGE}=={version}",
            ],
            check=True,
        )
        installed = json.loads(report.read_text(encoding="utf-8"))["install"]
    found = [(item["metadata"]["name"], item["metadata"]["version"]) for item in installed]
    return sorted((name, number) for name, number in found if name != PACKAGE)


def update_formula(version: str, release: dict[str, tuple[str, str]]) -> None:
    """Write the new source URL and one pinned `resource` block per dependency."""
    url, sha = release["sdist"]
    blocks = []
    for name, number in resolve_dependencies(version):
        source_url, source_sha = fetch_release(name, number)["sdist"]
        blocks.append(
            f'  resource "{name}" do\n    url "{source_url}"\n    sha256 "{source_sha}"\n  end\n'
        )
    text = FORMULA.read_text(encoding="utf-8")
    text = re.sub(r'^  url "[^"]+"', f'  url "{url}"', text, count=1, flags=re.MULTILINE)
    text = re.sub(r'^  sha256 "[^"]+"', f'  sha256 "{sha}"', text, count=1, flags=re.MULTILINE)
    start = text.index('  depends_on "python@3.13"\n') + len('  depends_on "python@3.13"\n')
    end = text.index("  def install\n")
    FORMULA.write_text(
        text[:start] + "\n" + "\n".join(blocks) + "\n" + text[end:], encoding="utf-8"
    )


def update_scoop(version: str, release: dict[str, tuple[str, str]]) -> None:
    """Write the version, wheel URL and hash."""
    manifest = json.loads(SCOOP.read_text(encoding="utf-8"))
    manifest["version"] = version
    manifest["url"], manifest["hash"] = release["bdist_wheel"]
    SCOOP.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    """Parse arguments and update both files."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True, help="A version that is on PyPI")
    version = parser.parse_args().version
    release = fetch_release(PACKAGE, version)
    update_scoop(version, release)
    update_formula(version, release)
    print(f"Scoop and Homebrew now install {PACKAGE} {version}.")


if __name__ == "__main__":
    main()
