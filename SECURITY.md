# Security Policy

Because **DevSweep** inspects and removes local filesystem directories, global caches, AI models, and unused Docker resources, safety and security are first-class priorities.

## Supported Versions

| Version | Supported |
| :--- | :---: |
| `1.1.x` | ✅ Active support |
| `1.0.x` | ⚠️ Security fixes only |
| `< 1.0` | ❌ Upgrade to `1.1.x` |

## Safety Architecture & Verification Matrix

Every destructive path in DevSweep is guarded by explicit invariants and backed by automated tests across Windows, macOS, and Linux (Python 3.10–3.13), including Hypothesis property-based filesystem tests.

| Protection Layer | Threat Mitigated | Implementation | Automated Tests |
| :--- | :--- | :--- | :--- |
| **4-Tier Risk Classification** | Treating slow-to-rebuild models or build outputs as trivial cache | `devsweep/risk.py` (`classify_risk`, `filter_by_max_risk`) | `tests/test_v1_1_reliability.py`, `tests/test_property_filesystem.py` |
| **Protected OS Paths & Scope Containment** | Deleting filesystem roots, `$HOME`, OS trees, or paths outside target root | `devsweep/cleaner.py` (`is_protected_path`, `validate_deletion_target`) | `tests/test_cleaner.py`, `tests/test_property_filesystem.py` |
| **Symlink & Windows NTFS Junction Guard** | Traversing or deleting targets outside workspace via symlinks/reparse points (Python 3.10–3.14) | `devsweep/utils.py` (`is_path_junction`), `devsweep/cleaner.py` (`_find_symlink_or_junction_in_ancestors`) | `tests/test_cleaner.py`, `tests/test_v04_features.py` |
| **Symlink-Safe Read-Only Recovery** | `os.chmod` following a symlink to weaken permissions on files outside workspace | `devsweep/utils.py` (`_handle_readonly_retry`) | `tests/test_v1_1_reliability.py` |
| **TOCTOU Pre-Delete Revalidation** | Symlink ancestor swap, newly git-tracked files, or post-scan modifications between scan and delete | `devsweep/cleaner.py` (`delete_folders`, `validate_deletion_target`) | `tests/test_v1_1_reliability.py` |
| **Active Virtualenv / Self-Protection Guard** | Deleting the active `VIRTUAL_ENV`, `CONDA_PREFIX`, or `sys.prefix` running DevSweep | `devsweep/utils.py` (`is_active_virtualenv`), `devsweep/scanner.py`, `devsweep/cleaner.py` | `tests/test_v1_0_features.py` |
| **In-Use Directory Detection (Best-Effort)** | Interrupting running builds/processes holding active locks (`.terraform.tfstate.lock.info`, `.cargo-lock`, Gradle/Next locks, Windows lock probe, Linux `/proc/*/cwd`) | `devsweep/activity.py` (`detect_directory_in_use`) | `tests/test_v1_1_reliability.py` |
| **Git-Tracked & Dirty Repo Guards** | Wiping committed `build/`/`dist/`/`out/`/`target/` assets or uncommitted workspace state | `devsweep/utils.py` (`has_git_tracked_files`, `is_git_repo_dirty`), `devsweep/scanner.py`, `devsweep/cleaner.py` | `tests/test_v04_features.py`, `tests/test_v1_0_features.py`, `tests/test_v1_1_reliability.py` |
| **`.env` Secret File Protection** | Mistaking `.env` dotenv secrets for a Python virtualenv directory | `devsweep/scanner.py` (`is_valid_python_venv`) | `tests/test_scanner.py`, `tests/test_property_filesystem.py` |
| **Reversible Trash / Recycle Bin** | Permanent accidental deletion (`--trash` via native `send2trash`) | `devsweep/cleaner.py` (`delete_folders`) | `tests/test_v04_features.py`, `tests/test_v1_1_reliability.py` |
| **Non-Destructive Docker & Ollama Ops** | Deleting unattached named database volumes or corrupting Ollama blob stores | `devsweep/docker_cleaner.py`, `devsweep/ollama_manager.py` (`ollama rm`) | `tests/test_docker.py`, `tests/test_v04_features.py`, `tests/test_v1_0_features.py` |
| **Transactional & Atomic Locked History** | Misreporting partial failures or corrupting `history.json` under concurrent runs | `devsweep/history.py` (`_history_file_lock`, atomic `os.replace`), `devsweep/cleaner.py` (`CleanupStatus`) | `tests/test_v1_1_reliability.py` |

> **Transparency on In-Use Detection:** OS-level process detection is intentionally zero-dependency and best-effort (active virtualenv, known build lockfiles, Windows lock probe, and Linux `/proc/*/cwd`). It cannot detect every open file handle across all OS permission boundaries; always combine it with `--dry-run` or `--trash` on active workspaces.

## Reporting a Vulnerability

If you discover a safety bypass (such as symlink/junction traversal, protected-path bypass, command injection, or unintended file deletion), **please do not open a public GitHub issue**.

Instead, report it privately via:
- **GitHub Security Advisories** (preferred): Go to the **Security** tab → **Advisories** → **Report a vulnerability**.
- **Email:** [vuloc668165@gmail.com](mailto:vuloc668165@gmail.com) with subject `[Security] DevSweep - <short summary>`.

Please include reproduction steps, OS/Python version, and expected vs. actual behavior. You can expect an initial response within 72 hours.
