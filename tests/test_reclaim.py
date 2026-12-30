"""reclaim on all three systems, driven by recorded answers so every branch runs on every CI machine."""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from pathlib import Path

import pytest
from typer.testing import CliRunner

from devsweep import cli_reclaim, reclaim
from devsweep.cli import app
from devsweep.hold import hold_item, new_hold
from devsweep.i18n import _TEXT, current_language
from devsweep.reclaim import Holder, linux_holders, macos_holders, windows_holders

runner = CliRunner()


def answers(table: dict[str, str]) -> reclaim.Run:
    def run(command: Sequence[str]) -> str | None:
        line = " ".join(command)
        return next((text for start, text in table.items() if line.startswith(start)), None)

    return run


def test_windows_lists_each_disk_once(tmp_path: Path) -> None:
    docker = tmp_path / "docker_data.vhdx"
    ubuntu = tmp_path / "ext4.vhdx"
    docker.write_bytes(b"x" * 100)
    ubuntu.write_bytes(b"x" * 50)
    holders = windows_holders(
        [("docker-desktop", tmp_path / "other.vhdx"), ("Ubuntu", ubuntu)], [docker], on_battery=True
    )
    assert [(item.name, item.size_bytes) for item in holders] == [
        ("Docker Desktop disk", 100),
        ("WSL disk of Ubuntu", 50),
    ]
    assert "battery" in holders[0].before[0]
    steps = "\n".join(holders[0].steps)
    assert steps.index("fstrim") < steps.index("wsl --shutdown") < steps.index("compact vdisk")
    assert "attach vdisk readonly" in steps
    assert "sparse" not in steps, "Microsoft blocks sparse mode because it can corrupt data"


def test_macos(tmp_path: Path) -> None:
    support = tmp_path / "Library/Developer/Xcode/iOS DeviceSupport/18.0"
    support.mkdir(parents=True)
    (support / "symbols").write_bytes(b"x" * 300)
    archives = tmp_path / "Library/Developer/Xcode/Archives/App"
    archives.mkdir(parents=True)
    (archives / "App.ipa").write_bytes(b"x" * 900)
    raw = tmp_path / "Library/Containers/com.docker.docker/Data/vms/0/data/Docker.raw"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"x" * 4096)
    runtimes = {
        "A": {"runtimeIdentifier": "com.apple.CoreSimulator.SimRuntime.iOS-18-0", "sizeBytes": 7},
        "B": {"runtimeIdentifier": "com.apple.CoreSimulator.SimRuntime.iOS-26-1", "sizeBytes": 8},
    }
    holders = macos_holders(tmp_path, answers({"xcrun simctl runtime list": json.dumps(runtimes)}))
    by_name = {item.name: item for item in holders}
    assert by_name["iOS simulator runtimes (2)"].size_bytes == 15
    assert "iOS-26-1" in by_name["iOS simulator runtimes (2)"].why
    assert by_name["Xcode device symbols"].size_bytes == 300
    assert "Docker Desktop disk" in by_name
    assert not any("Archives" in item.path for item in holders)


@pytest.mark.parametrize("text", ["", "not json", "[1, 2]", "null", '{"a": 1}'])
def test_macos_survives_strange_answers(tmp_path: Path, text: str) -> None:
    assert macos_holders(tmp_path, answers({"xcrun": text})) == []


def test_linux_hidden_docker_store(tmp_path: Path) -> None:
    store = tmp_path / "docker/overlay2/layer"
    store.mkdir(parents=True)
    (store / "file").write_bytes(b"x" * 2 * 1024 * 1024)
    root = tmp_path / "docker"
    new = f"overlayfs|{root}|[[driver-type io.containerd.snapshotter.v1]]"
    old = f"overlay2|{root}|[[Backing Filesystem extfs]]"
    question = "docker info --format {{.Driver}}"
    (found,) = linux_holders(answers({question: new}), tmp_path)
    assert found.name == "Old Docker image store"
    assert found.size_bytes == 2 * 1024 * 1024
    assert not any("rm -rf" in step for step in found.steps)
    assert linux_holders(answers({question: old}), tmp_path) == []


def test_linux_snaps_and_logs(tmp_path: Path) -> None:
    snaps = tmp_path / "var/lib/snapd/snaps"
    snaps.mkdir(parents=True)
    (snaps / "core22_100.snap").write_bytes(b"x" * 70)
    listing = (
        "Name    Version  Rev  Tracking  Publisher  Notes\n"
        "core22  1        100  latest    canonical  base,disabled\n"
        "core22  2        101  latest    canonical  base\n"
    )
    docker = f"{tmp_path / 'nowhere'}|json-file"
    holders = linux_holders(
        answers({"snap list": listing, "docker info --format {{.DockerRootDir}}": docker}), tmp_path
    )
    by_name = {item.name: item for item in holders}
    assert by_name["Old snap revisions (1)"].size_bytes == 70
    assert by_name["Old snap revisions (1)"].steps == ["sudo snap remove core22 --revision=100"]
    assert by_name["Docker container logs"].size_bytes is None


def test_nothing_installed_means_nothing_found(tmp_path: Path) -> None:
    silent = answers({})
    assert linux_holders(silent, tmp_path) == []
    assert macos_holders(tmp_path, silent) == []
    assert windows_holders([], []) == []


def test_missing_command_is_an_answer() -> None:
    assert reclaim.run_command(["devsweep-no-such-tool"]) is None


def test_reclaim_runs_on_this_machine() -> None:
    result = runner.invoke(app, ["reclaim", "--json"])
    assert result.exit_code == 0, result.output
    assert isinstance(json.loads(result.output)["holders"], list)


def test_reclaim_prints_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    holder = Holder("Disk", "/x", None, "Because.", ["Be careful."], ["do-this --now"])
    monkeypatch.setattr(cli_reclaim, "find_holders", lambda: [holder])
    output = runner.invoke(app, ["reclaim"]).output
    for expected in ("Disk", "unknown", "Be careful.", "do-this --now", "only measured"):
        assert expected in output


# ---- Home screen and languages ----


def test_home_screen(tmp_path: Path) -> None:
    assert "devsweep plan" in runner.invoke(app, []).output
    folder = tmp_path / "node_modules"
    folder.mkdir()
    hold_item(new_hold("test"), folder, size_bytes=5_000_000, kind="node_modules")
    assert "4.8 MB waiting" in runner.invoke(app, []).output


def test_vietnamese(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEVSWEEP_LANG", "vi")
    assert "Bạn muốn làm gì?" in runner.invoke(app, []).output


def test_language_choice(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEVSWEEP_LANG")
    if os.name != "nt":
        monkeypatch.setenv("LC_ALL", "vi_VN.UTF-8")
        assert current_language() == "vi"
        monkeypatch.setenv("LC_ALL", "C")
        assert current_language() == "en"
    monkeypatch.setenv("DEVSWEEP_LANG", "fr")
    assert current_language() == "en"


@pytest.mark.parametrize("key", _TEXT)
def test_translations_use_the_same_values(key: str) -> None:
    from string import Formatter

    english, vietnamese = (
        {name for _, name, _, _ in Formatter().parse(text) if name} for text in _TEXT[key]
    )
    assert english == vietnamese
