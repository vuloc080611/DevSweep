# 🧹 DevSweep

[![CI](https://github.com/vuloc080611/DevSweep/actions/workflows/ci.yml/badge.svg)](https://github.com/vuloc080611/DevSweep/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/devsweep-cli.svg)](https://pypi.org/project/devsweep-cli/)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://github.com/vuloc080611/DevSweep/blob/main/LICENSE)
[![Built with Typer & Rich](https://img.shields.io/badge/CLI-Typer%20%2B%20Rich-purple.svg)](https://typer.tiangolo.com/)

**DevSweep** is a fast, safe, cross-platform Python CLI that scans your workspaces and reclaims gigabytes of disk space from forgotten build artifacts, dependency folders (`node_modules`, `.venv`, `target`, `.next`, `__pycache__`, …), and unused Docker resources — with built-in dry-run previews, interactive selection, `.devsweepignore` rules, and strict safety guardrails.

---

## Demo

<p align="center">
  <img src="https://raw.githubusercontent.com/vuloc080611/DevSweep/main/assets/demo.gif" alt="DevSweep CLI Demo" width="760" />
</p>

---

## Features

| Category | Capabilities |
| :--- | :--- |
| **Multi-ecosystem Detection** | Automatically detects `node_modules`, `.venv`, `venv`, virtualenv `.env` (verified by markers so secret `.env` files are never touched), `target` (Rust/Java), `dist`, `build`, `__pycache__`, `.next`, `.nuxt`, `coverage`, `.pytest_cache`, `.gradle`, `.turbo`, `.parcel-cache`, `.mypy_cache`, and `.ruff_cache` |
| **Fast & Accurate Scanner** | Streaming `os.scandir()` traversal, automatic pruning inside matched folders (prevents nested double-counting), symlink & Windows NTFS junction safety, multi-path scanning, `--max-depth`, and smart `devsweep scan ~` |
| **Safe Deletion Engine** | Multi-layer protection blocking filesystem roots (`/`, `C:\`, `D:\`), user `$HOME`, and OS system trees (`C:\Windows`, `/usr`, `/etc`, `/System`, …); enforces allowed cleanup scope and handles `PermissionError`/`OSError` gracefully |
| **Interactive & Dry-Run Modes** | `--dry-run` preview banner, interactive checkbox selector (`1,3-5`, `all`, `none`, `done`, `q`), explicit confirmation prompt (default `No`), and `--yes` for automation |
| **Ignore System** | Full `.gitignore`-style `.devsweepignore` and `--ignore-file` support with strict precedence: `CLI --exclude` > `.devsweepignore` > default ignores (`.git`, `.idea`, `.vscode`, `.hg`, `.svn`) |
| **Docker Cleanup** | `devsweep docker scan` and `devsweep docker clean` for dangling images, stopped containers, unused volumes, and build cache — never force-removes in-use images or running containers |
| **Polished Terminal UI** | Color-coded Rich tables, progress spinners, multi-path progress bars, summary panels, helpful error hints, and `--no-color` ASCII-safe output for CI/logs |

---

## Installation

### Requirements
- **Python 3.10+**
- Optional: **Docker CLI** (only required for `devsweep docker ...` commands)

### Install from PyPI (Recommended)

```bash
pip install devsweep-cli
```

### Standard Install (from source)

```bash
git clone https://github.com/vuloc080611/DevSweep.git
cd DevSweep
pip install .
```

### Editable / Development Install

```bash
git clone https://github.com/vuloc080611/DevSweep.git
cd DevSweep
pip install -e ".[dev]"
# or alternatively:
pip install -e .
pip install -r requirements-dev.txt
```

### Verify Installation

```bash
devsweep --version
devsweep --help
# Also works via Python module execution:
python -m devsweep --version
```

> **Windows PATH note:** If `pip` installs into user site-packages (`%APPDATA%\Python\Python3xx\Scripts`) and prints a PATH warning, either add that `Scripts` folder to your system `PATH`, install inside a virtual environment, or run via `python -m devsweep`.

---

## Usage Examples

### Scanning Directories

```bash
# Scan the current directory
devsweep scan

# Scan one or more target directories
devsweep scan ./frontend ./backend

# Limit traversal depth and exclude specific directories or patterns
devsweep scan ~/projects --max-depth 2 --exclude "*backup*" --exclude vendor

# Smart home directory scan (focuses on common workspace folders like Projects, workspace, Desktop, Documents)
devsweep scan ~

# Preview scan with dry-run notice or plain text output (CI-friendly)
devsweep scan ./projects --dry-run --no-color

# Machine-readable JSON output for jq, CI pipelines, or dashboards
devsweep scan ./projects --json | jq '.total_reclaimable_bytes'

# Filter by specific artifact types (repeatable or comma-separated)
devsweep scan ./projects --type node_modules --type pycache
```

### Cleaning Folders Safely

```bash
# Always preview first with --dry-run
devsweep clean ./projects --dry-run

# Interactively toggle folders to delete (supports 1,3-5, all, none, done, q)
devsweep clean ./projects --interactive

# Clean multiple paths, keeping specific directories excluded
devsweep clean ./web ./api --exclude legacy --interactive

# Non-interactive cleanup (skips confirmation prompt)
devsweep clean ./projects --yes

# Clean only specific artifact categories
devsweep clean ./projects --type node_modules --type __pycache__ --yes
```

### Cleaning Unused Docker Resources

```bash
# List dangling images, stopped containers, unused volumes, and reclaimable build cache
devsweep docker scan

# Export unused Docker resources as JSON
devsweep docker scan --json

# Preview Docker cleanup without removing anything
devsweep docker clean --dry-run

# Interactively choose which unused Docker resources to remove
devsweep docker clean --interactive

# Remove all discovered unused Docker resources without prompting
devsweep docker clean --yes
```

> **Safety guarantee:** `devsweep docker clean` removes stopped containers before dangling images/volumes and never uses `--force` on images or containers, so active containers and in-use images are never touched.

---

## Commands & Flags Reference

### Global Options

| Option | Short | Description |
| :--- | :---: | :--- |
| `--version` | `-V` | Show DevSweep version and exit |
| `--no-color` | | Disable colored output and Unicode emojis |
| `--help` | | Show help message and usage examples |

### Commands

| Command | Description |
| :--- | :--- |
| `devsweep scan [PATHS...]` | Scan one or more directories and display cleanable folders |
| `devsweep clean [PATHS...]` | Scan and safely delete cleanable folders |
| `devsweep docker scan` | List unused Docker images, containers, volumes, and build cache |
| `devsweep docker clean` | Safely remove unused Docker resources |
| `devsweep version` | Display the installed DevSweep version |

### `scan` & `clean` Options

| Option | Short | Commands | Description |
| :--- | :---: | :--- | :--- |
| `--max-depth INT` | `-d` | `scan`, `clean` | Maximum directory depth to descend (`0` scans nothing inside root) |
| `--exclude PATTERN` | `-e` | `scan`, `clean` | Exclude matching folder name or relative glob pattern (repeatable) |
| `--type CATEGORY` | `-t` | `scan`, `clean` | Filter by artifact category, e.g. `node_modules`, `pycache`, `venv` (repeatable or comma-separated) |
| `--ignore-file PATH` | | `scan`, `clean` | Use a custom ignore file instead of auto-discovered `.devsweepignore` |
| `--dry-run` | `-n` | `scan`, `clean`, `docker` | Show what would be targeted without deleting anything |
| `--json` | | `scan`, `docker scan` | Emit pure machine-readable JSON (suppresses spinners and banners) |
| `--interactive` | `-i` | `clean`, `docker clean` | Interactively select items (`1,3-5`, `all`, `none`, `done`, `q`) |
| `--yes` | `-y` | `clean`, `docker clean` | Skip confirmation prompt before deletion |
| `--no-color` | | all | Disable ANSI color output |

---

## Ignore System (`.devsweepignore`)

Place a `.devsweepignore` file inside your workspace root (or pass `--ignore-file <path>`) using standard `.gitignore` syntax:

```gitignore
# Comments start with '#'
archive/
vendor/

# Anchor to scan root only (ignores ./dist but still scans ./apps/web/dist)
/dist

# Wildcards and double-star paths
*backup*
packages/**/legacy

# Negation ('!') overrides earlier rules or default ignores
!important_backup
!.vscode
```

### Precedence Order (Highest to Lowest)
1. **CLI `--exclude` flags** (always win, cannot be overridden by ignore files)
2. **`--ignore-file` or `.devsweepignore`** (supports `!` negation to re-include paths)
3. **Default ignores** (`.git`, `.idea`, `.vscode`, `.hg`, `.svn`)

---

## Contributing

Contributions, bug reports, and feature ideas are welcome! Please read [CONTRIBUTING.md](https://github.com/vuloc080611/DevSweep/blob/main/CONTRIBUTING.md) for development setup, test commands, and commit guidelines, and [SECURITY.md](https://github.com/vuloc080611/DevSweep/blob/main/SECURITY.md) for reporting safety or security issues.

---

## License

Released under the [MIT License](https://github.com/vuloc080611/DevSweep/blob/main/LICENSE).
