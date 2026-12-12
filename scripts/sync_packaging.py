"""Sync real PyPI sdist & wheel URLs and SHA256 hashes into packaging manifests.

Usage:
    python scripts/sync_packaging.py --version 1.0.0
"""

from __future__ import annotations

import argparse
import json
import re
import urllib.request
from pathlib import Path

PYPI_JSON_URL = "https://pypi.org/pypi/devsweep-cli/{version}/json"


def fetch_pypi_release_assets(version: str) -> tuple[str, str, str, str]:
    """Return (sdist_url, sdist_sha256, wheel_url, wheel_sha256) from PyPI JSON API."""
    url = PYPI_JSON_URL.format(version=version)
    req = urllib.request.Request(url, headers={"User-Agent": "DevSweep-Packaging-Sync/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    sdist_url = sdist_sha = wheel_url = wheel_sha = ""
    for file_info in data.get("urls", []):
        packagetype = file_info.get("packagetype")
        digests = file_info.get("digests", {})
        if packagetype == "sdist":
            sdist_url = str(file_info["url"])
            sdist_sha = str(digests["sha256"])
        elif packagetype == "bdist_wheel":
            wheel_url = str(file_info["url"])
            wheel_sha = str(digests["sha256"])

    if not (sdist_url and sdist_sha and wheel_url and wheel_sha):
        raise RuntimeError(f"Incomplete PyPI release files for devsweep-cli=={version}")
    return sdist_url, sdist_sha, wheel_url, wheel_sha


def update_homebrew_formula(formula_path: Path, sdist_url: str, sdist_sha: str) -> None:
    """Update url and sha256 fields in packaging/homebrew/devsweep.rb."""
    text = formula_path.read_text(encoding="utf-8")
    text = re.sub(r'^\s*url\s+"[^"]+"', f'  url "{sdist_url}"', text, count=1, flags=re.MULTILINE)
    text = re.sub(
        r'^\s*sha256\s+"[^"]+"', f'  sha256 "{sdist_sha}"', text, count=1, flags=re.MULTILINE
    )
    formula_path.write_text(text, encoding="utf-8")


def update_scoop_manifest(manifest_path: Path, version: str, wheel_url: str, wheel_sha: str) -> None:
    """Update version, url, and hash fields in packaging/scoop/devsweep.json."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["version"] = version
    manifest["url"] = wheel_url
    manifest["hash"] = wheel_sha
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync PyPI release URLs/SHA256 into packaging/.")
    parser.add_argument("--version", required=True, help="Published PyPI version (e.g. 1.0.0)")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    sdist_url, sdist_sha, wheel_url, wheel_sha = fetch_pypi_release_assets(args.version)

    hb_path = repo_root / "packaging" / "homebrew" / "devsweep.rb"
    scoop_path = repo_root / "packaging" / "scoop" / "devsweep.json"

    update_homebrew_formula(hb_path, sdist_url, sdist_sha)
    update_scoop_manifest(scoop_path, args.version, wheel_url, wheel_sha)

    print(f"Synced DevSweep v{args.version}:")
    print(f"  Homebrew sdist sha256: {sdist_sha}")
    print(f"  Scoop wheel sha256:    {wheel_sha}")


if __name__ == "__main__":
    main()
