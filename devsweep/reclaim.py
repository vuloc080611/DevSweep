"""Space held by system tools: Docker, WSL, Xcode and snap. Measured here, freed by their own tools.

These files are live databases of other programs, so DevSweep never changes them. It says how large
they are and prints the owner's own commands. Every step was taken from the documentation of the
tool or from the people who maintain it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from devsweep.scanner import measure_dir

# Returns stdout, or None when the command is missing, fails or takes too long.
Run = Callable[[Sequence[str]], "str | None"]


@dataclass(slots=True)
class Holder:
    """One thing that keeps space. `size_bytes` is None when only an administrator may look."""

    name: str
    path: str
    size_bytes: int | None
    why: str
    before: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)


def run_command(command: Sequence[str]) -> str | None:
    """Run a read-only query."""
    try:
        done = subprocess.run(
            list(command),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def _file_size(path: Path) -> int | None:
    try:
        return path.stat().st_size
    except OSError:
        return None


def _allocated_size(path: Path) -> int | None:
    """Bytes a sparse file really occupies, which `st_size` overstates."""
    try:
        info = path.stat()
    except OSError:
        return None
    blocks = getattr(info, "st_blocks", None)
    return info.st_size if blocks is None else int(blocks) * 512


# ---- Windows ----


def wsl_disks() -> list[tuple[str, Path]]:
    """Read every WSL distribution and its disk file from the registry."""
    if sys.platform != "win32":
        return []
    import winreg

    disks: list[tuple[str, Path]] = []
    try:
        root = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Lxss"
        )
    except OSError:
        return []
    with root:
        for index in range(winreg.QueryInfoKey(root)[0]):
            try:
                with winreg.OpenKey(root, winreg.EnumKey(root, index)) as key:
                    name = str(winreg.QueryValueEx(key, "DistributionName")[0])
                    base = str(winreg.QueryValueEx(key, "BasePath")[0]).removeprefix("\\\\?\\")
                    try:
                        file_name = str(winreg.QueryValueEx(key, "VhdFileName")[0])
                    except OSError:
                        file_name = "ext4.vhdx"
            except OSError:
                continue
            disks.append((name, Path(base) / file_name))
    return disks


def docker_desktop_disks(local_app_data: Path) -> list[Path]:
    """Docker Desktop's data disk, in its current and its older location."""
    base = local_app_data / "Docker" / "wsl"
    return [
        path
        for path in (base / "disk" / "docker_data.vhdx", base / "data" / "ext4.vhdx")
        if path.is_file()
    ]


def is_on_battery() -> bool | None:
    """Return None when Windows does not say."""
    if sys.platform != "win32":
        return None
    import ctypes

    class PowerStatus(ctypes.Structure):
        _fields_ = (
            ("ACLineStatus", ctypes.c_ubyte),
            ("BatteryFlag", ctypes.c_ubyte),
            ("BatteryLifePercent", ctypes.c_ubyte),
            ("SystemStatusFlag", ctypes.c_ubyte),
            ("BatteryLifeTime", ctypes.c_ulong),
            ("BatteryFullLifeTime", ctypes.c_ulong),
        )

    status = PowerStatus()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        return None
    return {0: True, 1: False}.get(int(status.ACLineStatus))


# Marks freed blocks as empty. Without it, compacting gains almost nothing.
_DOCKER_TRIM = (
    "docker run --rm --privileged --pid=host alpine:3 "
    "nsenter -t 1 -m -- fstrim -v /var/lib/docker"
)


def _compact_steps(disk: Path) -> list[str]:
    return [
        "wsl --shutdown",
        "diskpart    (as administrator, then type these lines)",
        f'  select vdisk file="{disk}"',
        "  attach vdisk readonly",
        "  compact vdisk",
        "  detach vdisk",
        "  exit",
    ]


def windows_holders(
    distributions: Sequence[tuple[str, Path]],
    docker_disks: Sequence[Path],
    *,
    on_battery: bool | None = None,
) -> list[Holder]:
    """Disk files that grow when used and never shrink by themselves."""
    before = [
        "Plug in the charger. A power cut while compacting can damage the disk file.",
        "Back up Docker volumes and WSL files you cannot lose.",
        "Docker and WSL stop for 15 to 40 minutes.",
    ]
    if on_battery:
        before.insert(0, "You are on battery now.")
    holders = [
        Holder(
            "Docker Desktop disk",
            str(disk),
            _file_size(disk),
            "Removing images frees space inside this file, but the file itself never shrinks.",
            before,
            [
                "docker builder prune --filter until=168h",
                "docker image prune",
                _DOCKER_TRIM,
                "docker desktop stop",
                *_compact_steps(disk),
                "docker desktop start",
            ],
        )
        for disk in docker_disks
    ]
    docker_files = {os.path.normcase(str(disk)) for disk in docker_disks}
    for name, disk in distributions:
        if name.startswith("docker-desktop") or os.path.normcase(str(disk)) in docker_files:
            continue
        holders.append(
            Holder(
                f"WSL disk of {name}",
                str(disk),
                _file_size(disk),
                "Files you delete inside Linux leave this file as large as it was.",
                before,
                [
                    f"wsl -d {name} -- df -h /    (compare Used with the size above)",
                    f"wsl -d {name} -u root -- fstrim -v /",
                    *_compact_steps(disk),
                ],
            )
        )
    return holders


# ---- macOS ----


def macos_holders(home: Path, run: Run = run_command) -> list[Holder]:
    """Simulator runtimes, device symbols and Docker's disk. Never Xcode archives."""
    holders: list[Holder] = []
    runtimes = _simulator_runtimes(run)
    if runtimes:
        holders.append(
            Holder(
                f"iOS simulator runtimes ({len(runtimes)})",
                "/Library/Developer/CoreSimulator",
                sum(size for _, size in runtimes),
                "Xcode keeps old versions: " + ", ".join(name for name, _ in runtimes),
                steps=[
                    "xcrun simctl runtime delete --notUsedSinceDays 180 --dry-run",
                    "xcrun simctl runtime delete --notUsedSinceDays 180",
                    "xcrun simctl delete unavailable",
                ],
            )
        )
    developer = home / "Library" / "Developer"
    for name, path, why, steps in (
        (
            "Simulator devices",
            developer / "CoreSimulator" / "Devices",
            "Every simulated phone with its installed apps and data.",
            ["xcrun simctl delete unavailable"],
        ),
        (
            "Xcode device symbols",
            developer / "Xcode" / "iOS DeviceSupport",
            "One folder per iOS version you have connected. Xcode copies it again from the device.",
            [f'open "{developer / "Xcode" / "iOS DeviceSupport"}"',
             "Move versions you no longer debug to the Trash."],
        ),
    ):
        size = measure_dir(path) if path.is_dir() else None
        if size is not None and size.reclaimable > 0:
            holders.append(Holder(name, str(path), size.reclaimable, why, steps=steps))

    docker = home / "Library/Containers/com.docker.docker/Data/vms/0/data/Docker.raw"
    allocated = _allocated_size(docker)
    if allocated is not None:
        holders.append(
            Holder(
                "Docker Desktop disk",
                str(docker),
                allocated,
                "Finder shows the maximum size. This is what it really occupies, "
                "and it shrinks after a prune.",
                steps=[
                    "docker builder prune --filter until=168h",
                    "docker image prune",
                ],
            )
        )
    return holders


def _simulator_runtimes(run: Run) -> list[tuple[str, int]]:
    answer = run(["xcrun", "simctl", "runtime", "list", "-j"])
    if answer is None:
        return []
    try:
        listed = json.loads(answer)
        entries = listed.values() if isinstance(listed, dict) else listed
        return [
            (
                f"{str(entry.get('runtimeIdentifier', '')).rpartition('.')[2] or 'unknown'}",
                int(entry.get("sizeBytes") or 0),
            )
            for entry in entries
            if isinstance(entry, dict)
        ]
    except (ValueError, TypeError, AttributeError):
        return []


# ---- Linux ----


def linux_holders(run: Run = run_command, root: Path = Path("/")) -> list[Holder]:
    """Docker's hidden old image store, container logs, disabled snaps and the system journal."""
    return [
        holder
        for holder in (
            _hidden_docker_store(run),
            _container_logs(run),
            _disabled_snaps(run, root),
            _journal(root),
        )
        if holder is not None
    ]


def _docker_info(run: Run, template: str) -> str | None:
    answer = run(["docker", "info", "--format", template])
    return answer.strip() if answer else None


def _hidden_docker_store(run: Run) -> Holder | None:
    """After the move to the containerd store, images made with overlay2 stay on disk unseen."""
    answer = _docker_info(run, "{{.Driver}}|{{.DockerRootDir}}|{{.DriverStatus}}")
    if answer is None or answer.count("|") < 2:
        return None
    _, data_root, status = answer.split("|", 2)
    old_store = Path(data_root) / "overlay2"
    try:
        if "io.containerd.snapshotter" not in status or not old_store.is_dir():
            return None
    except OSError:
        return None
    size = measure_dir(old_store)
    if size is not None and size.apparent < 1024 * 1024:
        return None
    return Holder(
        "Old Docker image store",
        str(old_store),
        None if size is None else size.apparent,
        "Docker now uses the containerd store. Images and containers from before the switch are "
        "hidden, but still take space.",
        ["Old containers may hold data that is in no volume. Look before you prune."],
        [
            f"sudo du -sh {old_store}",
            'In /etc/docker/daemon.json set "features": {"containerd-snapshotter": false}',
            "sudo systemctl restart docker",
            "docker ps -a && docker images    (this is what was hidden)",
            "docker container prune && docker image prune -a",
            "Undo the change in daemon.json, then: sudo systemctl restart docker",
        ],
    )


def _container_logs(run: Run) -> Holder | None:
    data_root = _docker_info(run, "{{.DockerRootDir}}|{{.LoggingDriver}}")
    if data_root is None or not data_root.endswith("|json-file"):
        return None
    containers = Path(data_root.partition("|")[0]) / "containers"
    try:
        size: int | None = sum(log.stat().st_size for log in containers.glob("*/*-json.log*"))
        if not os.access(containers, os.R_OK | os.X_OK):
            size = None
    except OSError:
        size = None
    if size is not None and size < 100 * 1024 * 1024:
        return None
    return Holder(
        "Docker container logs",
        str(containers),
        size,
        "The json-file log driver has no size limit by default.",
        steps=[
            f"sudo sh -c 'du -ch {containers}/*/*-json.log | tail -1'",
            'In /etc/docker/daemon.json set "log-opts": {"max-size": "10m", "max-file": "3"}',
            "sudo systemctl restart docker    (applies to containers created from now on)",
        ],
    )


def _disabled_snaps(run: Run, root: Path) -> Holder | None:
    answer = run(["snap", "list", "--all"])
    if answer is None:
        return None
    old: list[tuple[str, str]] = []
    for line in answer.splitlines()[1:]:
        columns = line.split()
        if len(columns) >= 4 and "disabled" in columns[-1].split(","):
            old.append((columns[0], columns[2]))
    if not old:
        return None
    folder = root / "var" / "lib" / "snapd" / "snaps"
    sizes = [_file_size(folder / f"{name}_{revision}.snap") for name, revision in old]
    known = [size for size in sizes if size is not None]
    return Holder(
        f"Old snap revisions ({len(old)})",
        str(folder),
        sum(known) if known else None,
        "snapd keeps the previous version of every app so that it can go back.",
        steps=[f"sudo snap remove {name} --revision={revision}" for name, revision in old],
    )


def _journal(root: Path) -> Holder | None:
    folder = root / "var" / "log" / "journal"
    size = measure_dir(folder) if folder.is_dir() else None
    if size is None or size.apparent < 500 * 1024 * 1024:
        return None
    return Holder(
        "System journal",
        str(folder),
        size.apparent,
        "Logs of the system and its services.",
        steps=["sudo journalctl --vacuum-size=500M"],
    )


def find_holders() -> list[Holder]:
    """Look for everything this system may be holding on to, largest first."""
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        holders = windows_holders(
            wsl_disks(), docker_desktop_disks(local), on_battery=is_on_battery()
        )
    elif sys.platform == "darwin":
        holders = macos_holders(Path.home())
    else:
        holders = linux_holders()
    return sorted(holders, key=lambda item: item.size_bytes or 0, reverse=True)
