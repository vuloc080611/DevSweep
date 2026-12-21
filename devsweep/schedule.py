"""Safe, read-only scheduled audit snippet generator for Windows, macOS, Linux, and cron."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Literal

SchedulePlatform = Literal["auto", "windows", "macos", "linux", "cron"]
ScheduleCadence = Literal["daily", "weekly"]


def detect_schedule_platform() -> Literal["windows", "macos", "linux"]:
    """Detect the current operating system for schedule generation."""
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def build_read_only_audit_command(
    target_path: Path,
    *,
    warn_above: str | None = None,
) -> str:
    """Build a strictly non-destructive audit/check command for scheduled execution."""
    quoted_path = f'"{target_path}"'
    if warn_above:
        return f"devsweep check {quoted_path} --warn-above {warn_above}"
    return f"devsweep audit {quoted_path} --compare --no-color"


def generate_schedule_snippet(
    target_path: Path,
    *,
    platform: SchedulePlatform = "auto",
    cadence: ScheduleCadence = "weekly",
    warn_above: str | None = None,
) -> tuple[str, str]:
    """Generate a ready-to-use read-only OS scheduler snippet.

    Returns `(resolved_platform, snippet_text)`. Never generates destructive delete commands.
    """
    resolved = detect_schedule_platform() if platform == "auto" else platform
    cmd = build_read_only_audit_command(target_path, warn_above=warn_above)

    if resolved == "windows":
        sched_flag = "DAILY" if cadence == "daily" else "WEEKLY /D MON"
        snippet = (
            "# Windows Task Scheduler (read-only DevSweep audit — zero files deleted)\n"
            f'schtasks /Create /TN "DevSweepAudit" /SC {sched_flag} /ST 09:00 '
            f'/TR "cmd /c {cmd}" /F\n'
            '# Remove later with: schtasks /Delete /TN "DevSweepAudit" /F'
        )
        return resolved, snippet

    if resolved == "macos":
        interval_block = (
            "    <key>Hour</key><integer>9</integer>\n"
            "    <key>Minute</key><integer>0</integer>"
            if cadence == "daily"
            else "    <key>Weekday</key><integer>1</integer>\n"
            "    <key>Hour</key><integer>9</integer>\n"
            "    <key>Minute</key><integer>0</integer>"
        )
        snippet = (
            "# Save to ~/Library/LaunchAgents/com.devsweep.audit.plist\n"
            "# Load with: launchctl load ~/Library/LaunchAgents/com.devsweep.audit.plist\n"
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0">\n'
            "<dict>\n"
            "  <key>Label</key><string>com.devsweep.audit</string>\n"
            "  <key>ProgramArguments</key>\n"
            "  <array>\n"
            "    <string>/bin/sh</string>\n"
            "    <string>-lc</string>\n"
            f"    <string>{cmd}</string>\n"
            "  </array>\n"
            "  <key>StartCalendarInterval</key>\n"
            "  <dict>\n"
            f"{interval_block}\n"
            "  </dict>\n"
            "</dict>\n"
            "</plist>"
        )
        return resolved, snippet

    if resolved == "linux":
        on_calendar = "daily" if cadence == "daily" else "Mon *-*-* 09:00:00"
        snippet = (
            "# 1) Save to ~/.config/systemd/user/devsweep-audit.service\n"
            "[Unit]\n"
            "Description=DevSweep Read-Only Disk Audit\n\n"
            "[Service]\n"
            "Type=oneshot\n"
            f"ExecStart=/usr/bin/env sh -lc '{cmd}'\n\n"
            "# 2) Save to ~/.config/systemd/user/devsweep-audit.timer\n"
            "[Unit]\n"
            "Description=Run DevSweep Read-Only Disk Audit\n\n"
            "[Timer]\n"
            f"OnCalendar={on_calendar}\n"
            "Persistent=true\n\n"
            "[Install]\n"
            "WantedBy=timers.target\n\n"
            "# 3) Enable with: systemctl --user enable --now devsweep-audit.timer"
        )
        return resolved, snippet

    # Generic POSIX cron
    cron_expr = "0 9 * * *" if cadence == "daily" else "0 9 * * 1"
    snippet = (
        "# Add via `crontab -e` (read-only DevSweep audit — zero files deleted)\n"
        f"{cron_expr} {cmd} >> ~/.devsweep/audit-cron.log 2>&1"
    )
    return "cron", snippet
