# Changelog

All notable changes to **DevSweep** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.0] - 2026-12-05

### Added
- **Artifact Type Filtering (`#5`)**: Added repeatable/comma-separated `--type` (`-t`) flag to `devsweep scan` and `devsweep clean` (e.g. `--type node_modules --type pycache`), supporting canonical names and friendly aliases while preserving nested folder pruning.

### Fixed
- **PyPI Project Page Assets & Links**: Replaced relative `README.md` paths (`assets/demo.gif`, `LICENSE`, `CONTRIBUTING.md`, `SECURITY.md`) with absolute GitHub URLs so the animated demo GIF and documentation links render properly on `pypi.org/project/devsweep-cli/`.
- **PyPI Badge & Install Section**: Updated `README.md` with the live PyPI version badge and `pip install devsweep-cli` as the recommended installation method.

## [0.2.0] - 2026-12-05

### Added
- **JSON Output Mode (`#1`)**: Added `--json` flag to `devsweep scan` and `devsweep docker scan` for clean, machine-readable output (suppresses banners and spinners for piping to `jq` or CI scripts).
- **Additional Cache Detection (`#4`)**: Expanded directory scanner and color styling to detect `.gradle`, `.turbo`, `.parcel-cache`, `.mypy_cache`, and `.ruff_cache`.
- **Cross-Platform CI & PyPI Release Pipeline**: Added `.github/workflows/ci.yml` (Ruff, Mypy strict, 12-job OS × Python 3.10–3.13 matrix, and package install check) and `.github/workflows/release.yml` (automated wheel/sdist build, GitHub Release upload, and PyPI Trusted Publishing for `devsweep-cli`).
- **Community & Security Docs**: Added `SECURITY.md`, `.github/pull_request_template.md`, and an animated CLI demo GIF (`assets/demo.gif`) in `README.md`.

### Fixed
- **Python 3.10 & Strict Typing**: Ensured full Python 3.10 compatibility and resolved all `ruff` and `mypy --strict` checks.
- **Deterministic `--no-color` & macOS CI Tests**: Stripped all ANSI escape codes under `--no-color`, cleared color env vars in `tests/conftest.py`, and prevented Rich table wrapping issues on long macOS temporary paths.

## [0.1.0] - 2026-12-05

### Added
- **CLI Foundation**: Typer-based CLI (`devsweep`, `python -m devsweep`) with `scan`, `clean`, `docker scan`, `docker clean`, `version`, `--version`/`-V`, and `--no-color`.
- **Developer Artifact Scanner**: High-speed streaming `os.scandir()` scanner detecting `node_modules`, `.venv`, `venv`, marker-verified `.env` virtualenvs, `target`, `dist`, `build`, `__pycache__`, `.next`, `.nuxt`, `coverage`, and `.pytest_cache` with nested pruning and `PermissionError` resilience.
- **Multi-Path & Smart Home Scanning**: Support for scanning/cleaning multiple paths simultaneously, `--max-depth`, `--exclude`, default VCS/IDE ignores (`.git`, `.idea`, `.vscode`, `.hg`, `.svn`), and smart `devsweep scan ~` discovery.
- **Ignore System**: `.gitignore`-compatible `.devsweepignore` auto-discovery and `--ignore-file` with strict 3-tier priority (`CLI --exclude` > `.devsweepignore` > default ignore).
- **Safe Deletion Engine**: Protected path enforcement across Windows and POSIX roots/system trees, allowed-scope boundary checks, symlink/NTFS junction protection, dry-run mode, interactive checkbox selection (`all`, `none`, ranges), confirmation prompt (`--yes` override), deletion progress bar, and cleanup summary report.
- **Docker Cleanup**: Safe inspection and removal of dangling images, stopped containers, unused volumes, and reclaimable build cache via `devsweep docker scan` and `devsweep docker clean` with dry-run, interactive selection, and confirmation.
- **Rich Terminal UX**: Color-coded tables, consistent Unicode/ASCII-fallback icons, scanning spinner, overall multi-path progress bar, styled empty states, and error panels with troubleshooting hints.
- **Testing & Packaging**: Comprehensive `pytest` suite covering scanner, cleaner, display, Docker, ignore rules, CLI commands, and edge cases; standardized `pyproject.toml`, `requirements-dev.txt`, `README.md`, and `CONTRIBUTING.md`.
