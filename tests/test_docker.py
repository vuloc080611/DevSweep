"""Unit and CLI tests for Docker resource discovery and safe cleanup."""

import json
import shutil
import subprocess
from typing import Any

import pytest
from typer.testing import CliRunner

from devsweep.cli import app
from devsweep.docker import (
    check_docker_available,
    clean_docker_resources,
    is_docker_installed,
    parse_docker_size,
    scan_docker_resources,
)
from devsweep.models import DockerResource, DockerResourceType

runner = CliRunner()


def _completed(
    stdout: str = "", stderr: str = "", returncode: int = 0
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=["docker"],
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )


def test_parse_docker_size() -> None:
    """Verify Docker human-readable size strings parse cleanly across units."""
    assert parse_docker_size("") == 0
    assert parse_docker_size("0B") == 0
    assert parse_docker_size("512B") == 512
    assert parse_docker_size("12.5kB") == 12_500
    assert parse_docker_size("340MB") == 340_000_000
    assert parse_docker_size("1.5GB") == 1_500_000_000
    assert parse_docker_size("1MiB") == 1024 * 1024
    assert parse_docker_size("45.6MB (100%)") == 45_600_000
    assert parse_docker_size("2MB (virtual 150MB)") == 2_000_000


def test_check_docker_available_missing_and_daemon_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Docker check reports missing binary and unreachable daemon clearly."""
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    assert is_docker_installed() is False
    ok, reason = check_docker_available()
    assert ok is False
    assert reason is not None
    assert "not installed" in reason.lower()

    monkeypatch.setattr(shutil, "which", lambda _cmd: "/usr/bin/docker")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: _completed(
            stderr="Cannot connect to the Docker daemon",
            returncode=1,
        ),
    )
    ok2, reason2 = check_docker_available()
    assert ok2 is False
    assert reason2 is not None
    assert "not running" in reason2.lower()

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: _completed(stdout="27.3.1\n", returncode=0),
    )
    ok3, reason3 = check_docker_available()
    assert ok3 is True
    assert reason3 is None


def test_scan_docker_resources_parses_all_categories(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify scan lists dangling images, stopped containers, volumes, and build cache."""

    def fake_run(cmd: list[str], *args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[1] == "images":
            line = json.dumps(
                {
                    "ID": "sha256:1234567890abcdef",
                    "Repository": "<none>",
                    "Tag": "<none>",
                    "Size": "120MB",
                    "CreatedSince": "2 weeks ago",
                }
            )
            return _completed(stdout=line + "\n")
        if cmd[1] == "ps":
            line = json.dumps(
                {
                    "ID": "abcdef1234567890",
                    "Names": "old_worker",
                    "Status": "Exited (0) 3 days ago",
                    "Size": "5MB (virtual 200MB)",
                }
            )
            return _completed(stdout=line + "\n")
        if cmd[1] == "volume":
            anon = json.dumps(
                {
                    "Name": "a" * 64,
                    "Driver": "local",
                    "Labels": "com.docker.volume.anonymous=",
                }
            )
            named = json.dumps(
                {
                    "Name": "postgres_data",
                    "Driver": "local",
                    "Labels": "com.docker.compose.volume=postgres_data",
                }
            )
            return _completed(stdout=anon + "\n" + named + "\n")
        if cmd[1:3] == ["system", "df"] and "-v" in cmd:
            payload = json.dumps(
                {
                    "Volumes": [
                        {"Name": "a" * 64, "Size": "50MB"},
                        {"Name": "postgres_data", "Size": "500MB"},
                    ]
                }
            )
            return _completed(stdout=payload + "\n")
        if cmd[1:3] == ["system", "df"]:
            lines = "\n".join(
                [
                    json.dumps({"Type": "Images", "TotalCount": "5", "Reclaimable": "120MB"}),
                    json.dumps(
                        {
                            "Type": "Build Cache",
                            "TotalCount": "14",
                            "Reclaimable": "300MB (100%)",
                        }
                    ),
                ]
            )
            return _completed(stdout=lines + "\n")
        return _completed()

    monkeypatch.setattr(subprocess, "run", fake_run)

    resources = scan_docker_resources()
    by_type = {r.resource_type: r for r in resources}

    assert set(by_type.keys()) == {
        DockerResourceType.BUILD_CACHE,
        DockerResourceType.IMAGE,
        DockerResourceType.VOLUME,
        DockerResourceType.CONTAINER,
    }
    assert by_type[DockerResourceType.BUILD_CACHE].size_bytes == 300_000_000
    assert by_type[DockerResourceType.IMAGE].size_bytes == 120_000_000
    assert by_type[DockerResourceType.VOLUME].size_bytes == 50_000_000
    assert by_type[DockerResourceType.CONTAINER].size_bytes == 5_000_000
    # Largest resource sorted first
    assert resources[0].resource_type == DockerResourceType.BUILD_CACHE


def test_clean_docker_resources_safe_order_and_in_use_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify safe commands (no -f on images/containers), dependency order, and error handling."""
    executed_cmds: list[list[str]] = []

    def fake_run(cmd: list[str], *args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        executed_cmds.append(cmd)
        if cmd == ["docker", "image", "rm", "img_in_use"]:
            return _completed(stderr="image is being used by running container", returncode=1)
        return _completed(stdout="ok\n", returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    items = [
        DockerResource("build-cache", "Build Cache", DockerResourceType.BUILD_CACHE, 200),
        DockerResource("vol1", "vol1", DockerResourceType.VOLUME, 50),
        DockerResource("img_in_use", "<none>:<none>", DockerResourceType.IMAGE, 300),
        DockerResource("ctr1", "old_ctr", DockerResourceType.CONTAINER, 25),
    ]

    dry_res = clean_docker_resources(items, dry_run=True)
    assert dry_res.cleaned_count == 0
    assert dry_res.skipped_count == 4
    assert executed_cmds == []

    res = clean_docker_resources(items, dry_run=False)
    assert executed_cmds == [
        ["docker", "rm", "ctr1"],
        ["docker", "image", "rm", "img_in_use"],
        ["docker", "volume", "rm", "vol1"],
        ["docker", "builder", "prune", "-f"],
    ]
    assert res.cleaned_count == 3
    assert res.failed_count == 1
    assert res.reclaimed_bytes == 275
    assert "running container" in res.failed[0][1]


def test_cli_docker_commands_when_unavailable_and_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify `devsweep docker scan` and `docker clean` CLI flows with mocked Docker."""
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    missing_res = runner.invoke(app, ["docker", "scan"])
    assert missing_res.exit_code == 1
    assert "not installed" in missing_res.stdout.lower()

    sample_resources = [
        DockerResource(
            "sha256:aaa", "<none>:<none> (aaa)", DockerResourceType.IMAGE, 1024 * 1024, "1w ago"
        ),
        DockerResource("ctr1", "stopped_api", DockerResourceType.CONTAINER, 2048, "Exited"),
    ]
    monkeypatch.setattr("devsweep.cli.check_docker_available", lambda: (True, None))
    monkeypatch.setattr("devsweep.cli.scan_docker_resources", lambda: sample_resources)

    scan_res = runner.invoke(app, ["docker", "scan"])
    assert scan_res.exit_code == 0
    assert "Unused Docker Resources" in scan_res.stdout
    assert "stopped_api" in scan_res.stdout
    assert "Resources found: 2" in scan_res.stdout

    dry_res = runner.invoke(app, ["docker", "clean", "--dry-run"])
    assert dry_res.exit_code == 0
    assert "DRY RUN - No files will be deleted" in dry_res.stdout

    cancel_res = runner.invoke(app, ["docker", "clean"], input="n\n")
    assert cancel_res.exit_code == 0
    assert "Docker cleanup cancelled." in cancel_res.stdout

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: _completed(stdout="deleted\n", returncode=0),
    )
    yes_res = runner.invoke(app, ["docker", "clean", "--yes"])
    assert yes_res.exit_code == 0
    assert "Cleaned: 2 resource(s)" in yes_res.stdout
    assert "Errors: 0" in yes_res.stdout

    interactive_res = runner.invoke(
        app,
        ["docker", "clean", "-i"],
        input="1\ndone\ny\n",
    )
    assert interactive_res.exit_code == 0
    assert "Cleaned: 1 resource(s)" in interactive_res.stdout


def test_cli_docker_scan_json_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify `devsweep docker scan --json` emits pure JSON suitable for jq/CI piping."""
    sample_resources = [
        DockerResource(
            "sha256:aaa", "<none>:<none> (aaa)", DockerResourceType.IMAGE, 2048, "1w ago"
        ),
        DockerResource("ctr1", "stopped_api", DockerResourceType.CONTAINER, 1024, "Exited"),
    ]
    monkeypatch.setattr("devsweep.cli.check_docker_available", lambda: (True, None))
    monkeypatch.setattr("devsweep.cli.scan_docker_resources", lambda: sample_resources)

    res = runner.invoke(app, ["docker", "scan", "--dry-run", "--json"])
    assert res.exit_code == 0
    assert "\x1b[" not in res.stdout
    payload = json.loads(res.stdout)
    assert payload["count"] == 2
    assert payload["total_reclaimable_bytes"] == 3072
    assert payload["total_reclaimable_human"] == "3 KB"
    assert len(payload["resources"]) == 2
    assert payload["resources"][0]["resource_id"] == "sha256:aaa"
    assert payload["resources"][0]["resource_type"] == "image"
    assert payload["resources"][1]["name"] == "stopped_api"
    assert payload["resources"][1]["size_bytes"] == 1024
