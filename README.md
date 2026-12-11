# 🧹 DevSweep

[![CI](https://github.com/vuloc080611/DevSweep/actions/workflows/ci.yml/badge.svg)](https://github.com/vuloc080611/DevSweep/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/devsweep-cli.svg)](https://pypi.org/project/devsweep-cli/)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://github.com/vuloc080611/DevSweep/blob/main/LICENSE)
[![Built with Typer & Rich](https://img.shields.io/badge/CLI-Typer%20%2B%20Rich-purple.svg)](https://typer.tiangolo.com/)

**The safest all-in-one disk cleaner for modern developers.** Reclaim **10–100+ GB** from stale project artifacts (`node_modules`, `.venv`, `target`, `.next`, `.svelte-kit`, `.NET bin/obj`, …), **global package & AI/LLM caches** (HuggingFace, Ollama, Playwright, `uv`, `pnpm`, Gradle, Xcode), and **Docker clutter** — with **Recycle Bin (`--trash`) recovery**, **Git-tracked source protection**, and **Docker named-volume safety** built in.

---

## Demo

<p align="center">
  <img src="https://raw.githubusercontent.com/vuloc080611/DevSweep/main/assets/demo.gif" alt="DevSweep CLI Demo" width="760" />
</p>

### Real-World Before / After Example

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

## Why DevSweep? (Comparison)

| Capability | `npkill` | `kondo` | `docker system prune` | **DevSweep** |
| :--- | :---: | :---: | :---: | :---: |
| **Zero-install / isolated run** | `npx npkill` | Binary install | Docker CLI | **`uvx devsweep-cli`** / `pipx` / `uv tool` |
| **Multi-stack project artifacts (25+ types)** | Profiles | ✅ | ❌ | ✅ **+ Git-Tracked Source Guard** |
| **Move to Recycle Bin / Trash (`--trash`)** | ❌ Permanent | ❌ Permanent | ❌ Permanent | ✅ **Recoverable on Win / macOS / Linux** |
| **Protects Docker Named DB Volumes by default** | ❌ | ❌ | ⚠️ Risk with `--volumes` | ✅ **Protects named volumes automatically** |
| **Global Package, Browser & AI/LLM Caches** | ❌ | ❌ | ❌ | ✅ **HF, Ollama, Playwright, uv, pnpm, Gradle…** |
| **Stale-project filter (`--older-than 30d`)** | Shows date | ✅ | Filter only | ✅ **Project activity age + `--older-than`** |
| **One-command full-disk X-Ray & Lifetime Stats** | ❌ | ❌ | ❌ | ✅ **`devsweep audit` + `devsweep stats`** |

---

## Installation

### Try Instantly (No Permanent Install — like `npx`)

```bash
uvx devsweep-cli audit ~
```

### Recommended: Isolated Environment (`pipx` or `uv tool`)

Installing with `pipx` or `uv tool` keeps your global Python environment clean and avoids `PEP 668 externally-managed-environment` errors on Linux/macOS:

```bash
# Using pipx (recommended)
pipx install devsweep-cli

# Or using uv
uv tool install devsweep-cli
```

### Standard PyPI Install (`pip`)

```bash
pip install devsweep-cli
```

### Development Install (from source)

```bash
git clone https://github.com/vuloc080611/DevSweep.git
cd DevSweep
pip install -e ".[dev]"
```

### Verify Installation

```bash
devsweep --version
devsweep --help
```

### Shell Completion

DevSweep is built on Typer, so `devsweep` and every subcommand complete in your shell.

```bash
devsweep --install-completion   # install completion for the shell it detects
devsweep --show-completion      # print the script instead, to source it yourself
```

`--install-completion` detects your shell from the environment, writes the completion script into that shell's completion directory and prints the path it used, so completion takes effect in a new terminal. If it picks the wrong shell, run `--show-completion` and source the printed script from your own shell profile.

### Other Install Channels

Scoop and Homebrew packaging are not published yet. [`packaging/README.md`](packaging/README.md) has a starter Scoop manifest, a Homebrew formula skeleton, and the steps to fill them in for a release.

---

## Key Features

| Category | Capabilities |
| :--- | :--- |
| **One-Command Disk Audit** | `devsweep audit [PATH]` scans workspace artifacts, global package/browser/IDE caches, AI/ML caches, and Docker in parallel and shows a proportional bar breakdown + free disk space before/after |
| **25+ Stack Artifact Detection** | Detects `node_modules`, `.venv`, `venv`, marker-verified `.env`, `target`, `dist`, `build`, `out` (marker-verified), `.NET bin`/`obj` (marker-verified via `*.csproj`), `__pycache__`, `.next`, `.nuxt`, `.svelte-kit`, `.astro`, `.angular`, `coverage`, `.pytest_cache`, `.gradle`, `.turbo`, `.parcel-cache`, `.mypy_cache`, `.ruff_cache`, `.tox`, `.nox`, `.hypothesis`, `.dart_tool`, `.terraform` |
| **Ironclad Safety Guardrails** | **Git-Tracked Guard** (never deletes `build/` or `dist/` folders containing git-tracked source files), **Recycle Bin (`--trash`)**, OS root/system-tree protection, real symlink & Windows NTFS junction protection (Python 3.10–3.14), Windows `\\?\` long-path & read-only file handling, and hardlink size deduplication (`pnpm`/`uv`) |
| **Global & AI/ML Caches** | `devsweep global scan/clean` for HuggingFace Hub, PyTorch, Whisper, Ollama (safe tool-managed listing — never corrupts blobs), Playwright, Puppeteer, Cypress, `pip`, `uv`, `npm`, `pnpm` (`pnpm store prune`), `yarn`, `bun`, `cargo`, `go`, `gradle`, `nuget`, Android, and macOS Xcode `DerivedData` |
| **Safe Docker Cleanup** | `devsweep docker scan/clean` protects **named volumes** (e.g. Postgres/MySQL DB volumes) by default, supports `--type image|container|volume|build_cache`, removes containers before images/volumes, and never force-removes active resources |
| **Smart Filtering, Config & Stats** | `--older-than 30d`, `--min-size 50MB` / `--max-size 500MB` (support `50M`, `512MiB`), `--type`, `--sort size|age|path`, `--top N`, `--json`, `.devsweepignore`, `devsweep.toml`, and `devsweep stats` lifetime savings tracker |

---

## Usage Examples

### 1. Full Disk X-Ray Audit & Keyboard TUI

```bash
# Audit current workspace + global/AI caches + Docker in one shot
devsweep audit ~

# Launch the full keyboard-driven interactive TUI (↑/↓, Space, /, sort, Trash toggle)
devsweep tui ~/projects

# Machine-readable JSON output
devsweep audit ~ --json
```

### 2. Scan & Clean Stale Project Artifacts Safely

```bash
# Find artifacts in projects untouched for 30+ days, sorted oldest-first
devsweep scan ~/projects --older-than 30d --sort age

# Show top 10 largest artifacts at least 50MB
devsweep scan ~/projects --min-size 50MB --top 10

# Show artifacts between 50MB and 500MB
devsweep scan ~/projects --min-size 50MB --max-size 500MB

# Move stale artifacts to OS Recycle Bin / Trash interactively (recoverable!)
devsweep clean ~/projects --older-than 30d --trash --interactive

# Strict project-marker verification (requires Cargo.toml / package.json for target/build/dist)
devsweep scan ~/projects --strict-markers

# Show only the compact summary panel without listing every path
devsweep scan ~/projects --summary-only

# Clean everything EXCEPT Python virtualenvs
devsweep clean ~/projects --exclude-type venv --trash --interactive

# Generate and inspect a starter devsweep.toml configuration
devsweep config init
devsweep config show

# Save JSON reports to disk (supported on scan, audit, docker scan, and global scan)
devsweep audit ~ --json --output audit-report.json

# Filter by specific artifact categories
devsweep clean ./workspace --type node_modules --type pycache --trash --yes

# Keep the machine-readable report instead of printing it
devsweep scan ./projects --json --output reports/scan.json
```

### 3. Scan & Clean Global Developer & AI/ML Caches

```bash
# Inspect all global package, browser, IDE, and AI caches
devsweep global scan

# Focus specifically on AI/ML model caches (HuggingFace, PyTorch, Ollama, Whisper)
devsweep global scan --category ai

# Interactively clean package manager & browser caches
devsweep global clean --category packages --category browser --interactive
```

### 4. Safe Docker Cleanup (Database Named Volumes Protected!)

```bash
# Scan unused Docker resources (named DB volumes are protected automatically)
devsweep docker scan

# Clean only Docker build cache and dangling images
devsweep docker clean --type build_cache --type image --yes

# Explicitly inspect unattached named volumes (marked [NAMED - DATA RISK])
devsweep docker scan --include-named-volumes
```

### 5. Track Lifetime Reclaimed Space

```bash
devsweep stats
devsweep stats --json
```

---

## Configuration (`devsweep.toml`)

Save personal or workspace defaults in `./devsweep.toml` or `~/.config/devsweep/config.toml` (CLI flags always take precedence):

```toml
[clean]
trash = true

[scan]
older_than = "30d"
min_size = "10MB"
sort = "size"
strict_markers = false
exclude = ["vendor", "*archive*"]

[docker]
include_named_volumes = false
```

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
