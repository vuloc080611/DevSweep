# Packaging templates

Starter files for shipping DevSweep through package managers other than PyPI. `pip install devsweep-cli` (or `pipx install devsweep-cli`) stays the supported install path, nothing here is published, and neither template has been run on Windows or macOS in this repository, so treat them as a starting point for a release you test yourself.

## Scoop (Windows)

[`scoop/devsweep.json`](scoop/devsweep.json) installs the published wheel into the app directory with the `python` bucket's interpreter, then writes a `devsweep.cmd` shim that runs `python -m devsweep` with the installed packages on `PYTHONPATH`.

1. Build and publish the release: `python -m build`, then `twine upload dist/*`.
2. On the PyPI project's files page, copy the `devsweep_cli-<version>-py3-none-any.whl` URL into `url` and its SHA256 into `hash`.
3. Set `version` to match the wheel.
4. Install it locally and check the shim: `scoop install .\devsweep.json`, then `devsweep --version` and `devsweep scan . --dry-run`.
5. Submit the manifest to a bucket to publish it.

`checkver` follows the GitHub releases, so `scoop checkver` picks up a new tag and `autoupdate` rewrites the wheel URL for it. The `hash` still needs refreshing by hand until the manifest gets a hash URL.

## Homebrew (macOS and Linux)

[`homebrew/devsweep.rb`](homebrew/devsweep.rb) is a `Language::Python::Virtualenv` formula skeleton, the shape homebrew-core expects for a Python CLI.

1. Copy the sdist URL and its SHA256 from the PyPI files page into `url` and `sha256`.
2. From the checkout, run `brew update-python-resources packaging/homebrew/devsweep.rb`. It writes a pinned `resource` block for every runtime dependency, which is what makes the build reproducible without network access.
3. Install and test from source: `brew install --build-from-source ./packaging/homebrew/devsweep.rb`, then `brew test devsweep`.
4. Run `brew audit --new-formula devsweep` before submitting it to homebrew-core or a tap.
