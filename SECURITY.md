# Security Policy

Because **DevSweep** inspects and removes local filesystem directories, global caches, AI models, and unused Docker resources, safety and security are first-class priorities.

## Supported Versions

| Version | Supported |
| :--- | :---: |
| `2.x` | Yes |
| `1.3.x` | Fixes for wrong deletions only |
| `< 1.3` | No, please upgrade |

## What protects your files

Every check fails closed: no answer from Git, the file system or the process list means the folder stays. The same checks run when a folder is listed and again right before it moves.

| Risk | Protection | Code | Tests |
| :--- | :--- | :--- | :--- |
| Your own folder has the name of a build folder | A matching project file must be next to it | `scanner.py` (`classify_folder`) | `test_traps.py` |
| A build folder holds the only copy of something | Documents, databases, keys, signed releases and nested repositories lock it | `safety.py` (`find_content_lock`) | `test_traps.py` |
| Work that is not committed yet | Generic names must be ignored by Git and hold no tracked file | `safety.py` (`git_objection`), `scanner.py` (`has_git_tracked_files`) | `test_traps.py`, `test_v04_features.py` |
| Breaking an installed tool or app | Known tool and application folders are locked | `safety.py` (`locked_location`) | `test_traps.py` |
| Changing your mind | Folders are renamed into a holding area and can be put back | `hold.py` | `test_hold.py` |
| An edited or stale plan | `apply` treats the plan as a wish list and checks each entry again | `plan.py`, `cli_plan.py` | `test_plan.py` |
| An edited holding-area record | `purge` only deletes inside a holding area, never through a link | `hold.py` (`_is_inside_holding_area`) | `test_hold.py` |
| An AI agent cleaning on its own | Removing commands stop in an agent's shell | `agent_guard.py` | `test_plan.py` |
| Unfinished work in an agent's worktree | Anything uncommitted, hidden, loose, recent or different from the main checkout keeps it; the branch always stays | `worktrees.py` | `test_ai.py` |
| System folders, drive roots, your home folder | Refused, together with anything outside the folder you named | `cleaner.py` (`is_protected_path`, `validate_deletion_target`) | `test_cleaner.py`, `test_property_filesystem.py` |
| Links and NTFS junctions leading elsewhere | Never followed, checked again right before moving | `cleaner.py`, `utils.py` | `test_cleaner.py`, `test_v04_features.py`, `test_v1_1_reliability.py` |
| A folder that changed after the scan | Its modification time is compared before moving | `cleaner.py` | `test_v1_1_reliability.py`, `test_plan.py` |
| Folders in use, active virtualenvs | Lock files, the active environment, and on Linux the working folder of running processes | `activity.py`, `scanner.py` | `test_v1_1_reliability.py`, `test_v1_0_features.py` |
| Named Docker volumes and Ollama files | Named volumes are left out, models are removed with `ollama rm` | `docker.py`, `caches.py` | `test_docker.py`, `test_v04_features.py` |
| A broken history after a crash | Locked, atomic writes | `history.py` | `test_v1_1_reliability.py` |

**Known limits.** In-use detection cannot see every open file on every system. The content check looks at file names and at up to 20,000 entries per folder, so a very large build folder can hide something from it. The agent guard relies on environment variables that agents set, so it stops a cooperative agent, not a hostile program.

## Reporting a Vulnerability

If you discover a safety bypass (such as symlink/junction traversal, protected-path bypass, command injection, or unintended file deletion), **please do not open a public GitHub issue**.

Instead, report it privately via:
- **GitHub Security Advisories** (preferred): Go to the **Security** tab → **Advisories** → **Report a vulnerability**.
- **Email:** [vuloc668165@gmail.com](mailto:vuloc668165@gmail.com) with subject `[Security] DevSweep - <short summary>`.

Please include reproduction steps, OS/Python version, and expected vs. actual behavior. You can expect an initial response within 72 hours.
