# Security Policy

Because **DevSweep** inspects and deletes local filesystem directories and unused Docker resources, safety and security are first-class priorities.

## Supported Versions

| Version | Supported |
| :--- | :---: |
| `0.2.x` | ✅ |
| `0.1.x` | ⚠️ Security fixes only |

## Safety Design Principles

- **Protected Path Guards:** Refuses to delete filesystem roots, `$HOME`, or OS system directories across Windows, macOS, and Linux.
- **Symlink & NTFS Junction Protection:** Never follows symlinks or directory junctions during recursive traversal or deletion.
- **Secret Protection:** Only treats `.env` as a cleanable virtualenv when explicit Python virtualenv markers (`pyvenv.cfg`, `Scripts/python.exe`, `bin/activate`, etc.) are present — plain `.env` files are never matched.
- **Non-Destructive Docker Defaults:** Never invokes `--force` on Docker images or containers.

## Reporting a Vulnerability

If you discover a safety bypass (such as symlink/junction traversal, protected-path bypass, command injection, or unintended file deletion), **please do not open a public GitHub issue**.

Instead, report it privately via:
- **GitHub Security Advisories** (preferred): Go to the **Security** tab → **Advisories** → **Report a vulnerability**.
- **Email:** [vuloc668165@gmail.com](mailto:vuloc668165@gmail.com) with subject `[Security] DevSweep - <short summary>`.

Please include reproduction steps, OS/Python version, and expected vs. actual behavior. You can expect an initial response within 72 hours.
