# DevSweep guide

Everything beyond the [README](../README.md): risk tiers, the interactive screen, caches, reports, configuration and exit codes.

### 1. 4-Tier Risk Classification (`--max-risk`)

Not everything that can be re-downloaded is equally safe to delete. DevSweep classifies every discovered item before you decide:

| Tier | Meaning | Examples |
| :--- | :--- | :--- |
| **`SAFE`** | Instant to regenerate, zero user data | `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `.vite`, Docker build cache |
| **`REGENERABLE`** | Reinstallable dependencies or caches that take time/bandwidth | `node_modules`, `.venv`, Rust `target`, `.gradle`, `pip`/`uv`/`npm` caches |
| **`CAUTION`** | Potentially slow to re-download or contains build outputs / local models | `dist`, `build`, `out`, HuggingFace Hub & Ollama models, custom rules |
| **`PROTECTED`** | Active or stateful resources excluded by default | Active virtualenv, git-tracked folders, in-use locked directories, named Docker DB volumes |

`clean` and `plan` stop at `regenerable` unless you ask for more, because `dist` and `build` sometimes hold releases. `scan` lists everything.

```bash
# Inspect Disk Health Overview, Risk Breakdown, Top 10 Consumers & Historical Growth
devsweep audit ~ --top 10 --compare

# Get prioritized, rule-based cleanup recommendations (table or --json)
devsweep recommend ~/projects --stale-days 30

# Filter scan/clean/TUI by maximum risk ceiling
devsweep scan ~/projects --max-risk safe
devsweep clean ~/projects --max-risk caution -i
```

### 2. 4-Tab Universal Interactive TUI (`devsweep tui --all`)

Manage your workspace from one no-extra-dependency keyboard-driven dashboard (built on Rich):

```bash
# Single-tab project artifact TUI
devsweep tui ~/projects

# 4-Tab Universal TUI: [1: Projects | 2: Global & AI | 3: Docker | 4: Ollama LLMs]
devsweep tui --all
```

**Keyboard Controls:** `Tab` / `1`–`4` switch tabs • `↑`/`↓` (`j`/`k`) move • `Space` toggle • `a` all • `o` stale (`>30d`) • `n` none • `s` cycle sort • `t` switch between reversible and permanent • `/` live search • `i` Risk & Activity Inspector panel • `?` shortcuts overlay • `Enter` confirm • `q` quit.

### 3. Hardened Safety Engine & Cleanup History

- **TOCTOU Pre-Delete Revalidation:** Re-checks scope containment, symlink/NTFS junction ancestor chains, live git-tracked files, and post-scan modifications right before deleting (`--allow-modified` to override).
- **Symlink-Safe Read-Only Recovery:** Never calls `os.chmod()` on symlinks or Windows NTFS junctions during error recovery.
- **Best-Effort In-Use Detection:** Detects active virtualenvs, Terraform/Cargo/Gradle/Next.js lockfiles, Windows file locks, and Linux `/proc/*/cwd` handles (`--force-in-use` to override).
- **Holding area by default:** Cleaned folders are renamed into `~/.devsweep/hold`, or into `.devsweep-hold` at the top of the drive when they live on another one. `devsweep undo` moves them back and `devsweep purge` deletes them. `--trash` uses the OS Trash and `--permanent` skips both.
- **Transactional Cleanup & Atomic History:** Every cleanup run records per-item outcomes (`deleted`, `failed`, `skipped`), exact `CleanupStatus` (`SUCCESS`, `PARTIAL_SUCCESS`, `FAILED`), and a sequential `Cleanup ID` (`YYYYMMDD-NNN`) inside a process-locked atomic `history.json`.

```bash
devsweep history                     # Recent cleanups, with the space each one really freed
devsweep history show 20261217-001   # Per-item results and how to go back
devsweep history --json              # Machine-readable audit log
```

See the **Safety Verification Matrix** (mapping every protection layer to source code and automated tests) in [`SECURITY.md`](https://github.com/vuloc080611/DevSweep/blob/main/SECURITY.md).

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
devsweep global hf clean --interactive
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


## Configuration (`devsweep.toml`)

Save workspace or global defaults in `./devsweep.toml` or `~/.config/devsweep/config.toml` (validate with `devsweep config validate`):

```toml
[clean]
trash = false          # true: OS Trash instead of the holding area

[scan]
older_than = "30d"
protect_recent = "7d"
min_size = "10MB"
max_size = "5GB"
sort = "size"
strict_markers = true   # require a project file next to each folder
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
- uses: vuloc080611/DevSweep@v2.0.0
  with:
    path: "."
    warn-above: "2GB"
    fail-on-exceed: "false"
```

See the full **[Python SDK & Plugin Guide (`docs/SDK.md`)](SDK.md)** for custom providers, rule introspection (`devsweep rules`), read-only schedules (`devsweep schedule`), error handling, and exit codes.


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
