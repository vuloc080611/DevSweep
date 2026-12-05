"""Unit tests for DevSweep Rich display components."""

import json
import re
import sys
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path

import pytest
from rich.console import Console

from devsweep.display import (
    FOLDER_TYPE_STYLES,
    confirm_deletion,
    deletion_progress,
    format_docker_results_json,
    format_scan_results_json,
    get_console,
    get_folder_style,
    parse_index_tokens,
    scanning_spinner,
    select_folders_interactive,
    show_delete_summary,
    show_dry_run_banner,
    show_error,
    show_scan_results,
)
from devsweep.models import (
    DeleteResult,
    DockerResource,
    DockerResourceType,
    FolderType,
    ScanResult,
)

ANSI_COLOR_RE = re.compile(r"\x1b\[[0-9;]*m")


def test_get_folder_style_mapping() -> None:
    """Verify distinct styles exist for cleanable folder types with safe fallback."""
    cleanable_types = [
        FolderType.NODE_MODULES,
        FolderType.VENV,
        FolderType.RUST_TARGET,
        FolderType.DIST,
        FolderType.BUILD,
        FolderType.PYCACHE,
        FolderType.NEXT,
        FolderType.NUXT,
        FolderType.COVERAGE,
        FolderType.PYTEST_CACHE,
        FolderType.GRADLE,
        FolderType.TURBO,
        FolderType.PARCEL_CACHE,
        FolderType.MYPY_CACHE,
        FolderType.RUFF_CACHE,
    ]
    for folder_type in cleanable_types:
        assert folder_type in FOLDER_TYPE_STYLES
        assert get_folder_style(folder_type) == FOLDER_TYPE_STYLES[folder_type]
        assert get_folder_style(folder_type.value) == FOLDER_TYPE_STYLES[folder_type]

    assert get_folder_style("unknown_custom_type") == "white"


def test_show_scan_results_table_and_summary(tmp_path: Path) -> None:
    """Verify Rich table renders Path, Type, Size columns sorted largest-first."""
    now = datetime.now(tz=timezone.utc)
    small_venv = ScanResult(
        path=tmp_path / "api" / ".venv",
        size_bytes=512 * 1024,
        folder_type=FolderType.VENV,
        modified_time=now,
    )
    large_nm = ScanResult(
        path=tmp_path / "web" / "node_modules",
        size_bytes=2 * 1024 * 1024,
        folder_type=FolderType.NODE_MODULES,
        modified_time=now,
    )

    buffer = StringIO()
    console = Console(file=buffer, no_color=True, width=100, highlight=False)
    show_scan_results([small_venv, large_nm], console=console, base_path=tmp_path)
    output = buffer.getvalue()

    assert "Path" in output
    assert "Type" in output
    assert "Size" in output
    assert "node_modules" in output
    assert "venv" in output
    assert "2 MB" in output
    assert "512 KB" in output
    assert "2.5 MB" in output
    assert "Folders found: 2" in output
    assert output.index("node_modules") < output.index(".venv")


def test_show_scan_results_no_color_disables_ansi_sequences(tmp_path: Path) -> None:
    """Verify get_console(no_color=True) emits no ANSI color codes."""
    now = datetime.now(tz=timezone.utc)
    item = ScanResult(
        path=tmp_path / "node_modules",
        size_bytes=1024,
        folder_type=FolderType.NODE_MODULES,
        modified_time=now,
    )

    colored_buf = StringIO()
    colored_console = Console(
        file=colored_buf,
        force_terminal=True,
        color_system="truecolor",
        no_color=False,
        width=100,
    )
    show_scan_results([item], console=colored_console, base_path=tmp_path)
    assert ANSI_COLOR_RE.search(colored_buf.getvalue()) is not None

    plain_buf = StringIO()
    plain_console = Console(
        file=plain_buf,
        no_color=True,
        color_system=None,
        force_terminal=False,
        width=100,
        highlight=False,
    )
    show_scan_results([item], console=plain_console, base_path=tmp_path)
    assert ANSI_COLOR_RE.search(plain_buf.getvalue()) is None


def test_show_scan_results_default_signature_and_brackets_in_path(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify single-argument show_scan_results works and preserves literal brackets."""
    now = datetime.now(tz=timezone.utc)
    item = ScanResult(
        path=Path("workspace/app/[slug]/.next"),
        size_bytes=2048,
        folder_type=FolderType.NEXT,
        modified_time=now,
    )

    show_scan_results([item])
    captured = capsys.readouterr().out
    assert "[slug]" in captured
    assert ".next" in captured
    assert "2 KB" in captured


def test_show_scan_results_empty(tmp_path: Path) -> None:
    """Verify empty state displays a clear message and 0 B reclaimable."""
    buffer = StringIO()
    console = Console(file=buffer, no_color=True, width=100, highlight=False)
    show_scan_results([], console=console, base_path=tmp_path)
    output = buffer.getvalue()

    assert "No cleanable folders found" in output
    assert "0 B" in output


def test_scanning_spinner_and_show_error() -> None:
    """Verify scanning_spinner context manager and show_error execute cleanly."""
    buffer = StringIO()
    console = Console(file=buffer, no_color=True, width=100, highlight=False)
    with scanning_spinner(console, message="Scanning sample..."):
        pass
    show_error("Something went [wrong]", console=console)

    output = buffer.getvalue()
    assert "Error:" in output
    assert "Something went [wrong]" in output
    assert get_console(no_color=True).no_color is True


def test_show_dry_run_banner() -> None:
    """Verify dry-run banner prints the required safety message."""
    buffer = StringIO()
    console = Console(file=buffer, no_color=True, width=100, highlight=False)
    show_dry_run_banner(console)
    assert "DRY RUN - No files will be deleted" in buffer.getvalue()


def test_parse_index_tokens() -> None:
    """Verify index parser handles single items, ranges, and invalid inputs."""
    assert parse_index_tokens("1, 3-5 2", 5) == {1, 2, 3, 4, 5}

    with pytest.raises(ValueError, match="out of bounds"):
        parse_index_tokens("0", 3)
    with pytest.raises(ValueError, match="out of bounds"):
        parse_index_tokens("2-1", 3)
    with pytest.raises(ValueError, match="Unknown selection"):
        parse_index_tokens("abc", 3)


def test_select_folders_interactive_all_none_toggle_and_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify interactive selection supports all, none, toggling, error recovery, and quit."""
    now = datetime.now(tz=timezone.utc)
    small = ScanResult(tmp_path / "a" / ".venv", 100, FolderType.VENV, now)
    large = ScanResult(tmp_path / "b" / "node_modules", 500, FolderType.NODE_MODULES, now)

    buf = StringIO()
    console = Console(file=buf, no_color=True, width=100, highlight=False)
    monkeypatch.setattr(sys, "stdin", StringIO("all\nnone\n99\n1\ndone\n"))
    selected = select_folders_interactive([small, large], console=console, base_path=tmp_path)

    assert selected == [large]
    assert "out of bounds" in buf.getvalue()

    monkeypatch.setattr(sys, "stdin", StringIO("q\n"))
    cancelled = select_folders_interactive([small, large], console=console, base_path=tmp_path)
    assert cancelled == []


def test_confirm_deletion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify deletion confirmation returns True on 'y' and False on 'n' or EOF."""
    now = datetime.now(tz=timezone.utc)
    item = ScanResult(tmp_path / "node_modules", 1024, FolderType.NODE_MODULES, now)
    console = Console(file=StringIO(), no_color=True, width=100, highlight=False)

    monkeypatch.setattr(sys, "stdin", StringIO("y\n"))
    assert confirm_deletion([item], console=console) is True

    monkeypatch.setattr(sys, "stdin", StringIO("n\n"))
    assert confirm_deletion([item], console=console) is False

    monkeypatch.setattr(sys, "stdin", StringIO(""))
    assert confirm_deletion([item], console=console) is False


def test_deletion_progress_and_show_delete_summary(tmp_path: Path) -> None:
    """Verify deletion progress callback and cleanup report render clearly."""
    buf = StringIO()
    console = Console(file=buf, no_color=True, width=100, highlight=False)
    target = tmp_path / "[app]" / "node_modules"

    with deletion_progress(1, console) as on_progress:
        on_progress(target, 1, 1)

    result = DeleteResult(
        deleted=[target],
        failed=[(tmp_path / "bad" / ".venv", "Access denied")],
        skipped=[(tmp_path / "skip" / "dist", "Outside scope")],
        freed_bytes=2048,
    )
    show_delete_summary(result, console=console, base_path=tmp_path)
    output = buf.getvalue()

    assert "Cleanup Summary" in output
    assert "Deleted: 1 folder(s)" in output
    assert "Freed space: 2 KB" in output
    assert "Errors: 1" in output
    assert "Skipped: 1" in output
    assert "[Failed]" in output
    assert "Access denied" in output
    assert "[Skipped]" in output
    assert "Outside scope" in output


def test_format_scan_and_docker_results_json(tmp_path: Path) -> None:
    """Verify JSON formatters emit valid, sorted payloads with total reclaimable bytes."""
    now = datetime(2026, 12, 5, 10, 0, 0, tzinfo=timezone.utc)
    small = ScanResult(tmp_path / "Dự án" / ".venv", 512, FolderType.VENV, now)
    large = ScanResult(tmp_path / "web" / "node_modules", 2048, FolderType.NODE_MODULES, now)

    scan_payload = json.loads(format_scan_results_json([small, large], targets=[tmp_path]))
    assert scan_payload["targets"] == [str(tmp_path)]
    assert scan_payload["count"] == 2
    assert scan_payload["total_reclaimable_bytes"] == 2560
    assert scan_payload["total_reclaimable_human"] == "2.5 KB"
    assert [item["folder_type"] for item in scan_payload["items"]] == ["node_modules", "venv"]
    assert scan_payload["items"][0]["size_bytes"] == 2048
    assert scan_payload["items"][1]["path"] == str(small.path)
    assert scan_payload["items"][0]["modified_time"] == now.isoformat()

    docker_items = [
        DockerResource("sha256:abc", "<none>:<none>", DockerResourceType.IMAGE, 4096, "2d ago"),
        DockerResource("ctr1", "old_api", DockerResourceType.CONTAINER, 1024, "Exited"),
    ]
    docker_payload = json.loads(format_docker_results_json(docker_items))
    assert docker_payload["count"] == 2
    assert docker_payload["total_reclaimable_bytes"] == 5120
    assert docker_payload["total_reclaimable_human"] == "5 KB"
    assert docker_payload["resources"][0]["resource_id"] == "sha256:abc"
    assert docker_payload["resources"][1]["resource_type"] == "container"
