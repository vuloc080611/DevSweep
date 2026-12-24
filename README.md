# 🧹 DevSweep v1.3

[![CI](https://github.com/vuloc080611/DevSweep/actions/workflows/ci.yml/badge.svg)](https://github.com/vuloc080611/DevSweep/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/devsweep-cli.svg)](https://pypi.org/project/devsweep-cli/)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![Typed](https://img.shields.io/badge/typing-PEP%20561%20typed-blue.svg)](https://peps.python.org/pep-0561/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://github.com/vuloc080611/DevSweep/blob/main/LICENSE)

**Intelligent, risk-aware disk space management for developers** — **Understand** what consumes disk space, **Evaluate** cleanup risk before touching anything, and **Clean Safely** with TOCTOU revalidation, reversible Trash, and audit-grade history across **42+ developer stacks**, **31 global & AI/LLM caches**, and **Docker**.

---

## Quick Start (4 Steps)

```bash
# 1. Install in an isolated environment (or try zero-install via `uvx devsweep-cli audit ~`)
pipx install devsweep-cli

# 2. Understand: inspect disk health, risk tiers, top consumers, and historical growth
devsweep audit ~ --compare

# 3. Evaluate: get rule-based cleanup recommendations & dry-run preview (zero files deleted)
devsweep recommend ~/projects
devsweep clean ~/projects --dry-run

# 4. Clean safely: move selected artifacts to OS Trash, then review cleanup history
devsweep clean ~/projects --interactive --trash
devsweep history
```

Want to clean only low-risk caches automatically? Cap risk with `--max-risk safe`:

```bash
devsweep clean ~/projects --max-risk safe --trash --yes
```

---

## Demo

<p align="center">
  <img src="https://raw.githubusercontent.com/vuloc080611/DevSweep/main/assets/demo.gif" alt="DevSweep CLI Demo" width="760" />
</p>

### Real-World Disk Audit X-Ray

```text
$ devsweep audit ~
                         DevSweep Disk Audit X-Ray
╭────────────────────────────┬───────┬─────────────┬──────────────────────────────┬─────────────────────────────────────────╮
│ Category                   │ Items │ Reclaimable │ Share                        │ Next Step                               │
├────────────────────────────┼───────┼─────────────┼──────────────────────────────┼─────────────────────────────────────────┤
│ Project Artifacts          │    14 │      6.8 GB │ ██████░░░░░░░░░░░░░░░░░░  24%│ devsweep clean --trash -i               │
│ Global Pkg / Browser / IDE │     7 │      9.4 GB │ ████████░░░░░░░░░░░░░░░░  33%│ devsweep global clean -i                │
│ AI / ML Caches             │     2 │      8.1 GB │ ███████░░░░░░░░░░░░░░░░░  28%│ devsweep global clean --category ai -i  │
│ Docker Unused              │     5 │      4.2 GB │ ████░░░░░░░░░░░░░░░░░░░░  15%│ devsweep docker clean -i                │
╰────────────────────────────┴───────┴─────────────┴──────────────────────────────┴─────────────────────────────────────────╯
╭───────────────────────────── Audit Summary ──────────────────────────────╮
│ Total reclaimable: 28.5 GB                                               │
│ Disk free now:     18.2 GB  ->  after sweep: 46.7 GB / 512 GB            │
╰──────────────────────────────────────────────────────────────────────────╯
```

---

## Why DevSweep?

| Capability | `npkill` | `kondo` | `docker system prune` | **DevSweep v1.3** |
| :--- | :---: | :---: | :---: | :---: |
| **4-Tier Risk Classification** | ❌ | ❌ | ❌ | ✅ **`SAFE` / `REGENERABLE` / `CAUTION` / `PROTECTED`** |
| **TOCTOU & In-Use Protection** | ❌ | ❌ | ❌ | ✅ **Pre-delete revalidation, lock & active-venv guards** |
| **Transactional Cleanup & History** | ❌ | ❌ | ❌ | ✅ **`PARTIAL_SUCCESS` status + `devsweep history`** |
| **4-Tab Universal TUI (`--all`)** | Single list | ❌ | ❌ | ✅ **Projects • Global/AI • Docker • Ollama + Inspector** |
| **42+ Stacks + `[[custom_rules]]`** | Profiles | ~15 | ❌ | ✅ **42+ built-in + custom TOML rules with risk tiers** |
| **Granular AI/LLM Cleanup** | ❌ | ❌ | ❌ | ✅ **`ollama rm` per-model + HF Hub per-repo** |
| **CI/CD & Typed Python SDK** | ❌ | ❌ | Partial | ✅ **`doctor`, `check --fail`, `schema`, `py.typed` SDK** |

---

## Installation

### Try Instantly (Zero Install)

```bash
uvx devsweep-cli audit ~
```

### Recommended: Isolated Environment (`pipx` or `uv tool`)

```bash
pipx install devsweep-cli
# or
uv tool install devsweep-cli
```

### Standard PyPI Install (`pip`)

```bash
pip install devsweep-cli
```

### Verify & Run Environment Doctor

```bash
devsweep --version
devsweep doctor
```

### Shell Completion

```bash
devsweep --install-completion   # auto-detects PowerShell, bash, zsh, or fish
devsweep --show-completion      # print completion script to source manually
```

### Homebrew & Scoop Packaging

Release-synced templates live in [`packaging/`](https://github.com/vuloc080611/DevSweep/tree/main/packaging) (updated via `python scripts/sync_packaging.py --version <ver>`). See [`packaging/README.md`](https://github.com/vuloc080611/DevSweep/blob/main/packaging/README.md) for local tap/bucket install instructions.

---

## Core Capabilities

### 1. 4-Tier Risk Classification (`--max-risk`)

Not everything that can be re-downloaded is equally safe to delete. DevSweep classifies every discovered item before you decide:

| Tier | Meaning | Examples |
| :--- | :--- | :--- |
| **`SAFE`** | Instant to regenerate, zero user data | `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `.vite`, Docker build cache |
| **`REGENERABLE`** | Reinstallable dependencies or caches that take time/bandwidth | `node_modules`, `.venv`, Rust `target`, `.gradle`, `pip`/`uv`/`npm` caches |
| **`CAUTION`** | Potentially slow to re-download or contains build outputs / local models | `dist`, `build`, `out`, HuggingFace Hub & Ollama models, custom rules |
| **`PROTECTED`** | Active or stateful resources excluded by default | Active virtualenv, git-tracked folders, in-use locked directories, named Docker DB volumes |

```bash
# Inspect Disk Health Overview, Risk Breakdown, Top 10 Consumers & Historical Growth
devsweep audit ~ --top 10 --compare

# Get prioritized, rule-based cleanup recommendations (table or --json)
devsweep recommend ~/projects --stale-days 30

# Filter scan/clean/TUI by maximum risk ceiling
devsweep scan ~/projects --max-risk safe
devsweep clean ~/projects --max-risk regenerable --trash -i
```

### 2. 4-Tab Universal Interactive TUI (`devsweep tui --all`)

Manage your workspace from one no-extra-dependency keyboard-driven dashboard (built on Rich):

```bash
# Single-tab project artifact TUI
devsweep tui ~/projects

# 4-Tab Universal TUI: [1: Projects | 2: Global & AI | 3: Docker | 4: Ollama LLMs]
devsweep tui --all
```

**Keyboard Controls:** `Tab` / `1`–`4` switch tabs • `↑`/`↓` (`j`/`k`) move • `Space` toggle • `a` all • `o` stale (`>30d`) • `n` none • `s` cycle sort • `t` live Trash/Permanent toggle • `/` live search • `i` Risk & Activity Inspector panel • `?` shortcuts overlay • `Enter` confirm • `q` quit.

### 3. Hardened Safety Engine & Cleanup History

- **TOCTOU Pre-Delete Revalidation:** Re-checks scope containment, symlink/NTFS junction ancestor chains, live git-tracked files, and post-scan modifications right before deleting (`--allow-modified` to override).
- **Symlink-Safe Read-Only Recovery:** Never calls `os.chmod()` on symlinks or Windows NTFS junctions during error recovery.
- **Best-Effort In-Use Detection:** Detects active virtualenvs, Terraform/Cargo/Gradle/Next.js lockfiles, Windows file locks, and Linux `/proc/*/cwd` handles (`--force-in-use` to override).
- **Transactional Cleanup & Atomic History:** Every cleanup run records per-item outcomes (`deleted`, `failed`, `skipped`), exact `CleanupStatus` (`SUCCESS`, `PARTIAL_SUCCESS`, `FAILED`), and a sequential `Cleanup ID` (`YYYYMMDD-NNN`) inside a process-locked atomic `history.json`.

```bash
devsweep history                     # View recent cleanup transactions
devsweep history show 20261217-001   # Inspect per-item results & Trash recovery guidance
devsweep history --json              # Machine-readable audit log
```

See the full **Safety Verification Matrix** (mapping every protection layer to source code and automated tests) in [`SECURITY.md`](https://github.com/vuloc080611/DevSweep/blob/main/SECURITY.md).

### 4. 42+ Developer Stacks & User-Defined `[[custom_rules]]`

- **JS / TS / Frontend / Monorepo:** `node_modules`, `.next`, `.nuxt`, `.svelte-kit`, `.astro`, `.vite`, `.angular`, `.expo`, `.nx`, `.docusaurus`, `storybook-static`, `playwright-report`, `test-results`, `.turbo`, `.parcel-cache`, `dist`, `build`, `out` (marker-verified), `coverage`
- **Python:** `.venv`, `venv`, marker-verified `.env` virtualenvs (never touches `.env` secret files!), `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `.tox`, `.nox`, `.hypothesis`
- **Systems / Native / Functional:** Rust `target`, Zig `.zig-cache` & `zig-out` (`build.zig`), Elixir `_build` & `deps` (`mix.exs`), Haskell `.stack-work` & `dist-newstyle`, C/C++ `cmake-build-*` (`CMakeLists.txt`), .NET `bin`/`obj` (`*.csproj`/`*.fsproj`/`*.vbproj`), Java/Kotlin `.gradle`
- **Mobile / Game / Cloud IaC:** iOS `Pods` (`Podfile`), Dart/Flutter `.dart_tool`, Godot `.godot` (`project.godot`), Terraform `.terraform`, AWS CDK `cdk.out`, AWS SAM `.aws-sam`, Serverless `.serverless`
- **Custom Rules:** Add your own stacks (e.g. Unity `Library`, Unreal `Intermediate`) directly in `devsweep.toml` via `[[custom_rules]]`.

### 5. 31 Global Caches + Granular Ollama & HuggingFace Management

```bash
# Inspect all 31 global package, IDE, browser & AI/ML caches
devsweep global scan
devsweep global scan --category ai

# Granular per-model Ollama inspection & safe removal (via `ollama rm`, never raw blob deletion)
devsweep global ollama list
devsweep global ollama clean --interactive
devsweep global ollama clean llama3:8b --yes

# Granular per-repo HuggingFace Hub inspection & cleanup (models, datasets, spaces)
devsweep global hf scan
devsweep global hf clean --interactive --trash
```

Covers HuggingFace Hub, PyTorch, Whisper, Ollama, Playwright, Puppeteer, Cypress, `pip`, `uv`, Poetry, Conda, Pipenv, `npm`, `pnpm` (`pnpm store prune`), `yarn`, `bun`, Cargo, Go, Gradle, NuGet, Composer, Dart/Flutter Pub, Zig, `pre-commit`, Android, VS Code `CachedData`, Cursor `CachedData`, JetBrains, and macOS Xcode `DerivedData`, CocoaPods, and SwiftPM.

### 6. DevOps, CI/CD, Multi-Format Reports & Schemas

```bash
# Environment & safety diagnostics
devsweep doctor
devsweep doctor --json

# Disk-budget check for CI/cron (exits with code 10 if over budget)
devsweep check ~/projects --warn-above 5GB --fail

# Multi-format report exports (table, json, md, csv, html for audit)
devsweep scan ~/projects --format md --output report.md
devsweep audit ~ --format html --output audit.html
devsweep audit ~ --format csv --output audit.csv
devsweep docker scan --json --output docker.json

# Strict config validation (exits with code 3 on invalid devsweep.toml)
devsweep config init
devsweep config validate

# Formal Draft 2020-12 JSON Schemas (for IDE autocompletion & contract testing)
devsweep schema --target config --output devsweep.schema.json
devsweep schema --target scan
```

All JSON outputs include `"schema_version": "1.2"` for stable downstream integrations (with `devsweep schema --target history` and `--target recommend` included).

---

## Standardized Exit Codes

| Code | Meaning |
| :---: | :--- |
| `0` | Success (`ExitCode.SUCCESS`) |
| `1` | General runtime or validation error (`ExitCode.ERROR`) |
| `2` | CLI usage / invalid flag combination (`ExitCode.USAGE_ERROR`) |
| `3` | Invalid `devsweep.toml` syntax or schema (`ExitCode.CONFIG_ERROR`) |
| `4` | External tool unavailable — e.g. Ollama unreachable (`ExitCode.EXTERNAL_TOOL_ERROR`) |
| `5` | Partial cleanup failure — some items deleted, others failed (`ExitCode.PARTIAL_SUCCESS`) |
| `10` | Disk budget exceeded in `devsweep check --fail` (`ExitCode.THRESHOLD_EXCEEDED`) |

---

## Configuration (`devsweep.toml`)

Save workspace or global defaults in `./devsweep.toml` or `~/.config/devsweep/config.toml` (validate with `devsweep config validate`):

```toml
[clean]
trash = true
max_risk = "regenerable"

[scan]
older_than = "30d"
protect_recent = "7d"
min_size = "10MB"
max_size = "5GB"
max_risk = "caution"
sort = "size"
strict_markers = false
include_tracked = false
include_active_venv = false
skip_dirty = false
exclude = ["vendor", "*archive*"]
exclude_types = []

[docker]
include_named_volumes = false

[[custom_rules]]
name = "unity"
dirs = ["Library", "Temp"]
markers = ["ProjectSettings"]
risk = "regenerable"
```

---

## Public Python SDK, Plugins & GitHub Action

DevSweep ships with a PEP 561 `py.typed` marker, a modular `CleanupProvider` plugin architecture (`devsweep.providers` entry points), and an official composite GitHub Action (`action.yml`):

```python
from pathlib import Path
import devsweep

results = devsweep.scan_paths([Path("~/projects")], skip_dirty=True)
total_bytes = sum(item.size_bytes for item in results)
print(f"Found {len(results)} cleanable folders ({total_bytes:,} bytes)")
```

```yaml
# .github/workflows/disk-budget.yml
- uses: vuloc080611/DevSweep@v1.3.0
  with:
    path: "."
    warn-above: "2GB"
    fail-on-exceed: "false"
```

See the full **[Python SDK & Plugin Guide (`docs/SDK.md`)](https://github.com/vuloc080611/DevSweep/blob/main/docs/SDK.md)** for custom providers, rule introspection (`devsweep rules`), read-only schedules (`devsweep schedule`), error handling, and exit codes.

---

## Ignore System (`.devsweepignore`)

Place a `.devsweepignore` file inside your workspace root (or pass `--ignore-file <path>`) using `.gitignore` syntax:

```gitignore
archive/
vendor/
/dist
*backup*
!important_backup
```

**Precedence:** `CLI --exclude` > `--ignore-file` / `.devsweepignore` > default ignores (`.git`, `.idea`, `.vscode`, `.hg`, `.svn`).

---

## Contributing & Security

Contributions, bug reports, and feature ideas are welcome! Please read [CONTRIBUTING.md](https://github.com/vuloc080611/DevSweep/blob/main/CONTRIBUTING.md) and [SECURITY.md](https://github.com/vuloc080611/DevSweep/blob/main/SECURITY.md).

## License

Released under the [MIT License](https://github.com/vuloc080611/DevSweep/blob/main/LICENSE).
