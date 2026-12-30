# Changelog

All notable changes to **DevSweep** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [2.0.0] - 2026-12-30

Get your drive back without losing work: plan, apply, undo.

### Changed: what to know before you upgrade
- `clean` moves folders to a holding area on the same drive instead of deleting them. `devsweep undo` puts them back, `devsweep purge` frees the space. Scripts that need the old behaviour pass `--permanent`. `trash = false` in `devsweep.toml` now means the holding area.
- `dist`, `build` and `out` are in the caution tier and need `--max-risk caution` (or `--type`).
- `global clean` and `hf clean` use the OS Trash unless you pass `--permanent`.
- A folder is only recognised when the project file that explains it is next to it: `target` needs `Cargo.toml`, `pom.xml` or `build.sbt`, `.venv` needs `pyvenv.cfg`. `--names-only` restores matching by name, and puts those results in the caution tier.
- `devsweep` without a command shows a short home screen.
- SDK: `delete_folders` holds by default and checks Git, activity and contents unless told not to.

### Added
- `plan`, `apply`, `undo` and `purge`. A plan is a JSON file you can read, edit and review. `apply` checks every entry again and refuses plans older than seven days.
- `devsweep ai`: finds Git worktrees left by coding agents and removes only those where nothing would be lost. Reports what AI tools store, and can move the `state.vscdb.backup` that Cursor no longer updates.
- `devsweep ai skill`: a skill that lets an agent make plans. Commands that remove something stop when an agent runs them.
- `devsweep reclaim`: measures Docker Desktop, WSL, Xcode, snap and journal space and prints the steps to free it. Changes nothing.
- `rules --explain <path>` runs the real checks on one folder and says why it would go or stay.
- Vietnamese for the home screen and safety messages (`DEVSWEEP_LANG`).
- `uvx devsweep-cli` works without naming the command. This repository is also a Scoop bucket and a Homebrew tap.
- `audit --format html` and `config show --json`.

### Fixed
- Folders that only share a name with build output could be deleted: `photos/target`, `novel/build`, a `venv` that is not one.
- `dist`, `build` and similar folders are kept when they hold the only copy of a document, database, key or signed release, a nested repository, or work that is neither committed nor ignored.
- Folders inside nvm, Volta, VS Code extensions, `AppData` and other installed tools are never offered when you scan a parent folder.
- Uncommitted edits deep in a project count as activity, so `--older-than` no longer calls it idle.
- When Git did not answer, tracked files were treated as untracked. No answer now means keep.
- Files hard-linked by pnpm, uv or Bun were counted as reclaimable, and Trash moves as freed.
- `rules --explain` could disagree with what `scan` did.

## [1.3.0] - 2026-12-21

### Added
- **Modular Provider & Plugin Architecture (`devsweep/providers/`)**: Added `CleanupProvider` protocol, `BaseCleanupProvider`, `ProviderRegistry`, built-in adapters (`projects`, `global_caches`, `docker`, `ollama`, `huggingface`), fault-tolerant `importlib.metadata` entry-point plugin discovery (`devsweep.providers`), and the `devsweep providers [--json]` CLI command.
- **Rule Explainability (`devsweep rules`)**: Added `devsweep/rules.py` and `devsweep rules [--explain <dir>] [--custom-only] [--json]` to inspect active built-in/custom rules, markers, Git-guard status, and risk tiers.
- **Read-Only Scheduled Audit Generator (`devsweep schedule`)**: Added `devsweep/schedule.py` and `devsweep schedule` to generate safe, non-destructive Windows Task Scheduler, macOS `launchd`, Linux `systemd` timer, and `cron` audit snippets.
- **Official Composite GitHub Action (`action.yml`)**: Run DevSweep disk-budget checks directly in GitHub Actions with `GITHUB_STEP_SUMMARY` Markdown reports and structured outputs (`reclaimable-bytes`, `reclaimable-human`, `folder-count`, `exceeded`).
- **Public Python SDK & Plugin Guide (`docs/SDK.md`)**: Documented scanning, risk classification, recommendations, audit history, safe cleanup, custom plugin packaging, error handling, and exit codes.

## [1.2.0] - 2026-12-20

### Added
- **Historical Audit Comparison (`devsweep audit --compare`)**: Automatically records atomic audit snapshots (`~/.devsweep/audit_history.json`) and displays byte-level growth/reduction per category and stack (`Previous` → `Current` → `Change`) plus the fastest-growing stack (`--no-save` to skip recording).
- **Rule-Based Cleanup Recommendations (`devsweep recommend`)**: Transparent, deterministic recommendation engine (`devsweep/recommend.py`) prioritizing immediate `SAFE` / stale `REGENERABLE` cleanups ahead of `CAUTION` AI/ML model caches, with conservative recovery estimates (`--stale-days`, `--limit`, `--json`, and embedded in `devsweep audit`).
- **Expanded Disk Health Overview & Schema v1.2**: `devsweep audit` now reports `Total capacity`, `Disk used (%)`, `Disk free now`, `Potential cleanup`, `Protected data`, and `Estimated free (after sweep)` in both Rich and JSON outputs; bumped `SCHEMA_VERSION` to `"1.2"`, added `devsweep schema --target recommend`, and exported new audit-history and recommendation APIs from `devsweep`.

## [1.1.0] - 2026-12-17

### Added
- **Unified 4-Tier Risk Classification Engine (`devsweep/risk.py`)**: Every project artifact, global cache, AI/LLM model, and Docker resource is classified into **`SAFE`**, **`REGENERABLE`**, **`CAUTION`**, or **`PROTECTED`** with a human-readable explanation and recommended action.
  - Added `--max-risk safe|regenerable|caution` filtering across `devsweep scan`, `devsweep clean`, `devsweep tui`, and `devsweep.toml` (`[scan]` / `[clean]`), plus optional `risk` field on `[[custom_rules]]`.
- **Transactional Cleanup Engine & Standardized Partial-Failure Exit Code**:
  - Per-item `CleanupItemRecord` tracking (`path`, `size_bytes`, `action`, `outcome`, `risk_level`, `error`, `timestamp`) and explicit `CleanupStatus` (`SUCCESS`, `PARTIAL_SUCCESS`, `FAILED`, `NOTHING_TO_CLEAN`, `DRY_RUN`).
  - Added `ExitCode.PARTIAL_SUCCESS = 5` so scripts and CI pipelines never confuse partial cleanup failures with full success.
- **Audit-Grade Cleanup History (`devsweep history` & `devsweep history show <id>`)**:
  - New `devsweep/history.py` with cross-process file locking (`msvcrt` on Windows, `fcntl` on POSIX), in-process thread lock, crash-safe atomic writes (`tempfile` + `fsync` + `os.replace`), sequential IDs (`YYYYMMDD-NNN`), `--json` output, and transparent Trash recovery hints.
- **Best-Effort In-Use Directory Detection (`devsweep/activity.py`)**:
  - Detects active virtualenvs, Terraform/Cargo/Gradle/Next.js lockfiles, Windows locked files (`msvcrt.locking`), and Linux `/proc/*/cwd` handles before deletion (`--force-in-use` to override).
- **TOCTOU Pre-Delete Revalidation**:
  - Re-verifies target scope, symlink/NTFS junction ancestor chains, live git-tracked status, and post-scan directory modification timestamps immediately before deletion (`--allow-modified` to override).
- **Upgraded Disk Audit (`devsweep audit`) & TUI Inspector**:
  - `devsweep audit` now displays a **Risk Classification Breakdown** and **Top-N Space Consumers** (`--top N`) alongside category shares and disk capacity (`--json` includes `risk_breakdown` and `top_consumers`).
  - Both single-tab and 4-tab TUI Inspector panels (`i`) now display `Classification`, `Activity`, `Reason`, and `Recommended Action`.
- **Schema & SDK v1.1**:
  - Bumped `SCHEMA_VERSION` to `"1.1"` with additive fields and added `devsweep schema --target history`.
  - Exported `RiskLevel`, `RiskAssessment`, `CleanupStatus`, `CleanupItemRecord`, `classify_risk`, `filter_by_max_risk`, `detect_directory_in_use`, `load_history`, and `get_history_entry` from `devsweep`.
- **Property-Based & Reliability Test Suite**:
  - Added `tests/test_v1_1_reliability.py` and Hypothesis-powered `tests/test_property_filesystem.py` validating Unicode paths, canary/secret survival, TOCTOU guards, concurrent atomic history writes, and risk invariants.
- **Public Safety Verification Matrix**: Added an explicit protection-to-test verification table in `SECURITY.md`.

### Fixed
- **Symlink-Safe Read-Only Retry (`devsweep/utils.py`)**: `_handle_readonly_retry()` now refuses to run `os.chmod()` on symlinks or Windows NTFS junctions, eliminating a potential permission-change vector during `shutil.rmtree` error handling.
- **Documentation & Metadata Honesty**: Updated `pyproject.toml` classifier to `Development Status :: 4 - Beta`, clarified the Rich TUI as *no-extra-dependency*, and replaced unverified marketing claims in `README.md` with a concise Quick Start and evidence-backed safety documentation.

## [1.0.0] - 2026-12-12

### Added
- **4-Tab Universal Interactive TUI (`devsweep tui --all`)**: Manage **Projects**, **Global & AI Caches**, **Docker**, and **Ollama LLMs** inside one keyboard-driven Rich TUI (`Tab`/`1`–`4` tab switching, live `/` filter, `i` Inspector panel, `?` Keyboard Shortcuts overlay, live `t` Trash/Permanent toggle).
- **7 Layers of Safety**:
  - **Active Virtualenv / Self-Protection Guard**: Automatically detects `VIRTUAL_ENV`, `CONDA_PREFIX`, and `sys.prefix` in both scanner and cleaner so DevSweep never deletes the environment currently running it (`--include-active-venv` to inspect).
  - **Dirty Git Repository Guard (`--skip-dirty`)**: Skips cleanable folders inside Git repositories with uncommitted changes.
  - **Recent Work Protection (`--protect-recent <duration>`)**: Excludes recently edited projects (e.g. `--protect-recent 7d`).
- **42+ Developer Stacks & User-Defined `[[custom_rules]]`**: Added detection & marker-verified safety for `.nx`, `.docusaurus`, `storybook-static`, `playwright-report`, `test-results`, Zig (`.zig-cache`, `zig-out`), Elixir (`_build`, `deps`), Haskell (`.stack-work`, `dist-newstyle`), CMake (`cmake-build-*`), CocoaPods (`Pods`), Godot (`.godot`), and Cloud IaC (`cdk.out`, `.aws-sam`, `.serverless`), plus custom TOML rules via `[[custom_rules]]`.
- **31 Global Caches + Granular AI/LLM Management (`#19`)**:
  - Added Poetry, Conda, Pipenv, Composer, Dart/Flutter Pub, Zig, `pre-commit`, VS Code `CachedData`, Cursor `CachedData`, JetBrains IDE caches, and macOS CocoaPods & SwiftPM caches.
  - Added **`devsweep global ollama list`** and **`devsweep global ollama clean`** for per-model inspection and safe removal via `ollama rm <model>` (never raw blob deletion).
  - Added **`devsweep global hf scan`** and **`devsweep global hf clean`** for per-repo HuggingFace Hub model/dataset/space cleanup.
- **DevOps, CI/CD & Multi-Format Exports**:
  - **`devsweep doctor [--json]`**: Non-destructive diagnostics for Python/OS, Trash, Windows Long Paths, Git, Active Venv Guard, Docker, Ollama, `devsweep.toml`, and history storage.
  - **`devsweep check [PATHS...] --warn-above <SIZE> [--fail]`**: Disk-budget gate exiting with code `10` when reclaimable space exceeds threshold.
  - **`devsweep schema [--target config|scan|audit|docker|global|stats]`**: Emits formal Draft 2020-12 JSON Schemas; all JSON outputs now include `"schema_version": "1.0"`.
  - **`--format table|json|md|csv`** across `scan`, `audit`, `docker scan`, and `global scan`, plus global `-q`/`--quiet` flag.
  - **Strict Config Validation (`devsweep config validate [PATH]`)**: Rejects malformed TOML, unknown sections/keys, and invalid field types with deterministic exit code `3`.
  - **Maximum Size Filter (`--max-size`, `#18`)**: Complements `--min-size` on `scan`, `clean`, and `tui`.
- **Typed Public Python SDK & Release Hardening**:
  - Added PEP 561 `devsweep/py.typed`, standardized `ExitCode` (`0`, `1`, `2`, `3`, `4`, `10`), and clean top-level SDK exports from `devsweep`.
  - Added CI coverage gate, Node 24 Actions readiness (`FORCE_JAVASCRIPT_ACTIONS_TO_NODE24`), `SHA256SUMS.txt` release checksums, and `scripts/sync_packaging.py` for Homebrew & Scoop manifests.

## [0.6.0] - 2026-12-11

### Added
- **Summary-Only Scan Mode (`--summary-only` / `-s`, `#12`)**: Prints only the compact summary panel (total folders and reclaimable space) without listing every path.
- **Exclude Artifact Types (`--exclude-type` / `-X`)**: Skip specific artifact categories during `scan` and `clean` (e.g., `devsweep clean . --exclude-type venv --trash`).
- **Additional Frontend & Mobile Caches (`.vite`, `.expo`, `#13`)**: Expanded scanner detection and Rich styling for Vite and React Native / Expo build caches.
- **Unified JSON File Export (`--output` / `-o`, `#14`)**: Save machine-readable JSON reports directly to disk across `devsweep scan`, `devsweep audit`, `devsweep docker scan`, and `devsweep global scan`.
- **Configuration CLI (`devsweep config init` & `devsweep config show`)**: Generate a starter `devsweep.toml` (workspace or `--global`) and inspect active configuration settings with a single command.

## [0.5.0] - 2026-12-10

### Added
- **Full Keyboard-Driven Interactive TUI (`devsweep tui` & TTY-aware `devsweep clean -i`)**: Zero-dependency cross-platform TUI built on Rich `Live` + `msvcrt`/`termios` with `↑`/`↓` (`j`/`k`) navigation, `Space` toggle with live reclaimable space counter, `a` select all, `o` select stale (`>30d`), `n` select none, `s` live sort cycling (`size` → `age` → `path`), `t` live Trash/Permanent mode toggle, `/` live search filtering, `Enter` confirm, and automatic fallback to numeric prompts in non-TTY/CI environments.

## [0.4.0] - 2026-12-09

### Added
- **Unified Disk Audit X-Ray (`devsweep audit`)**: Scans project artifacts, global package/browser/IDE caches, AI/ML caches, and Docker in a single command, showing a proportional bar breakdown, live before/after free disk space, and next-step commands (`--json` supported).
- **Global Developer & AI/ML Cache Cleaner (`devsweep global scan/clean`)**: Discovers and safely cleans HuggingFace Hub, PyTorch, Whisper, Ollama (protected tool-managed listing so blobs are never corrupted), Playwright, Puppeteer, Cypress, `pip`, `uv`, `npm`, `pnpm` (`pnpm store prune`), `yarn`, `bun`, `cargo`, `go`, `gradle`, `nuget`, Android build cache, and macOS Xcode `DerivedData`.
- **Reversible Trash / Recycle Bin Support (`--trash` / `-T`)**: Moves cleaned directories to the native OS Recycle Bin / Trash via `send2trash` so accidental cleanups can be restored.
- **Docker Named-Volume Protection & `--type` Filtering (`#12`)**: Excludes unattached named volumes (such as Postgres/MySQL database volumes after `docker compose down`) by default with a clear protection notice; adds opt-in `--include-named-volumes` with `[NAMED - DATA RISK]` warnings and `--type image|container|volume|build_cache`.
- **Git-Tracked File Guard & Project-Marker Heuristics**: Automatically skips `build/`, `dist/`, `out/`, `target/`, `coverage/`, `bin/`, `obj/` folders that contain git-tracked source files (`--include-tracked` to override), enforces sibling manifest checks for `.NET` `bin`/`obj` and Next.js `out`, adds `--strict-markers`, and expands detection to `.svelte-kit`, `.astro`, `.angular`, `.dart_tool`, `.terraform`, `.tox`, `.nox`, and `.hypothesis`.
- **Smart Project Activity Age, `--older-than`, `--sort`, and `--top` (`#6`, `#10`)**: Displays color-coded project age in tables, supports `--older-than 30d|2w|3m|1y`, `--sort size|age|path`, `--top N`, and `'stale'` (`>30d`) quick-select in interactive mode.
- **Parallel Size Engine & Hardlink Deduplication**: Uses `ThreadPoolExecutor` for fast multi-project sizing and deduplicates `(st_dev, st_ino)` hardlinks so `pnpm`/`uv` sizes are never double-counted.
- **Configuration File (`devsweep.toml`) & Lifetime Stats (`devsweep stats`)**: Supports workspace/user TOML defaults and tracks cumulative disk space reclaimed across sweeps.
- **Minimum Size Filter (`#2`, `#11`)**: Supports `--min-size` with standard, shorthand (`50M`, `1G`), and IEC (`512MiB`) units.

### Fixed
- **Windows Python 3.10/3.11 NTFS Junction Detection**: Added `os.lstat` `IO_REPARSE_TAG_MOUNT_POINT` fallback when `os.path.isjunction` is unavailable.
- **Windows Read-Only Files & Extended-Length Paths (`\\?\`)**: Added `onexc`/`onerror` read-only attribute recovery in `safe_rmtree` and Win32 extended-length path handling for >260-char `node_modules` trees.
- **Installation Docs**: Added `uvx`, `uv tool install`, and `pipx install` as the recommended zero-pollution install methods alongside `pip`.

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
