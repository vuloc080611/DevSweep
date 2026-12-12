# Security Policy

Because **DevSweep** inspects and removes local filesystem directories, global caches, AI models, and unused Docker resources, safety and security are first-class priorities.

## Supported Versions

| Version | Supported |
| :--- | :---: |
| `1.0.x` | ✅ Active support |
| `0.6.x` | ⚠️ Security fixes only |
| `< 0.6` | ❌ Upgrade to `1.0.x` |

## 7 Layers of Safety

1. **Active Virtualenv / Self-Protection Guard:** Detects `VIRTUAL_ENV`, `CONDA_PREFIX`, and `sys.prefix` and blocks scanning/deleting the currently active environment by default.
2. **Git-Tracked File Guard:** Automatically skips `build/`, `dist/`, `out/`, `target/`, `coverage/`, `bin/`, and `obj/` folders containing git-tracked source files unless explicitly overridden with `--include-tracked`.
3. **Dirty Git Repository Guard (`--skip-dirty`) & Recent Work Shield (`--protect-recent`):** Prevents cleaning artifacts inside repositories with uncommitted changes or recently touched projects.
4. **Reversible Trash / Recycle Bin (`--trash`):** Uses native OS Recycle Bin / Trash via `send2trash` so accidental cleanups can be recovered.
5. **Protected Path & Scope Containment:** Refuses to delete filesystem roots, `$HOME`, OS system directories, or paths outside explicitly targeted root directories across Windows, macOS, and Linux.
6. **Symlink, NTFS Junction & Secret Protection:** Never follows or deletes symlinks or Windows NTFS junctions (Python 3.10–3.14); only treats `.env` as a virtualenv when explicit Python virtualenv markers (`pyvenv.cfg`, `Scripts/python.exe`, `bin/activate`) are present — `.env` secret files are never matched.
7. **Non-Destructive Docker & Ollama Operations:** Protects unattached named Docker volumes (database storage) by default, never invokes `--force` on Docker images/containers, and removes Ollama models strictly through `ollama rm <model>` rather than deleting raw blob files.

## Reporting a Vulnerability

If you discover a safety bypass (such as symlink/junction traversal, protected-path bypass, command injection, or unintended file deletion), **please do not open a public GitHub issue**.

Instead, report it privately via:
- **GitHub Security Advisories** (preferred): Go to the **Security** tab → **Advisories** → **Report a vulnerability**.
- **Email:** [vuloc668165@gmail.com](mailto:vuloc668165@gmail.com) with subject `[Security] DevSweep - <short summary>`.

Please include reproduction steps, OS/Python version, and expected vs. actual behavior. You can expect an initial response within 72 hours.
