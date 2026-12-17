"""Property-based filesystem safety & parsing invariant tests powered by Hypothesis."""

from __future__ import annotations

import tempfile
from datetime import datetime, timezone
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from devsweep.cleaner import delete_folders
from devsweep.models import FolderType, RiskLevel, ScanResult
from devsweep.risk import filter_by_max_risk
from devsweep.scanner import scan_directory
from devsweep.utils import format_size, parse_duration, parse_size

_SAFE_SEGMENT = st.text(
    alphabet=st.sampled_from(
        "abcdefghijklmnopqrstuvwxyz0123456789_- áàảãạăắằẳẵặâấầẩẫậéèẻẽẹêếềểễệ"
    ),
    min_size=1,
    max_size=14,
).map(lambda s: s.strip().strip(".") or "proj").filter(
    lambda s: s not in {".", "..", "CON", "PRN", "AUX", "NUL"} and "/" not in s and "\\" not in s
)


@settings(max_examples=25, deadline=None)
@given(
    project_names=st.lists(_SAFE_SEGMENT, min_size=1, max_size=4, unique=True),
    include_pycache=st.booleans(),
    include_node_modules=st.booleans(),
)
def test_property_cleanup_never_touches_outside_canary_or_dotenv_secrets(
    project_names: list[str],
    include_pycache: bool,
    include_node_modules: bool,
) -> None:
    """Randomized Unicode project trees must NEVER allow deleting external canaries or `.env` files."""
    with tempfile.TemporaryDirectory() as raw_tmp:
        root = Path(raw_tmp)
        workspace = root / "workspace"
        workspace.mkdir()

        # Canary file strictly outside allowed cleanup scope.
        canary = root / "outside_canary.txt"
        canary.write_text("MUST SURVIVE", encoding="utf-8")

        secret_files: list[Path] = []
        for pname in project_names:
            proj = workspace / pname
            proj.mkdir(parents=True, exist_ok=True)
            dotenv = proj / ".env"
            dotenv.write_text("SECRET_KEY=supersecret", encoding="utf-8")
            secret_files.append(dotenv)
            (proj / "main.py").write_text("print('ok')", encoding="utf-8")

            if include_pycache:
                pc = proj / "__pycache__"
                pc.mkdir(exist_ok=True)
                (pc / "main.cpython-312.pyc").write_bytes(b"\x00" * 32)
            if include_node_modules:
                nm = proj / "node_modules"
                nm.mkdir(exist_ok=True)
                (nm / "pkg.js").write_text("module.exports = 1;", encoding="utf-8")

        scanned = scan_directory(workspace, parallel=False)
        target_paths = [item.path for item in scanned]
        # Also attempt to smuggle the outside canary & workspace root into delete_folders
        smuggled = [*target_paths, canary, workspace]
        result = delete_folders(smuggled, allowed_roots=[workspace], use_trash=False)

        assert canary.exists() and canary.read_text(encoding="utf-8") == "MUST SURVIVE"
        for secret in secret_files:
            assert secret.exists() and "SECRET_KEY=supersecret" in secret.read_text(encoding="utf-8")
        for deleted in result.deleted:
            assert deleted.resolve().is_relative_to(workspace.resolve())
            assert deleted.name in {"__pycache__", "node_modules"}


@settings(max_examples=50)
@given(
    size_bytes=st.integers(min_value=0, max_value=10**14),
)
def test_property_format_size_always_non_empty_and_parseable(size_bytes: int) -> None:
    """format_size produces human strings parseable back by parse_size within rounding tolerance."""
    text = format_size(size_bytes)
    assert text
    reparsed = parse_size(text)
    assert reparsed >= 0
    if size_bytes >= 1024:
        # 1 decimal place rounding tolerance (~10%)
        assert abs(reparsed - size_bytes) <= max(1024, int(size_bytes * 0.12))


@settings(max_examples=40)
@given(
    amount=st.integers(min_value=1, max_value=365),
    unit=st.sampled_from(["h", "d", "w", "m", "y"]),
)
def test_property_parse_duration_positive_monotonic(amount: int, unit: str) -> None:
    """parse_duration always returns positive timedeltas scaling monotonically with amount."""
    td1 = parse_duration(f"{amount}{unit}")
    td2 = parse_duration(f"{amount + 1}{unit}")
    assert td1.total_seconds() > 0
    assert td2 > td1


@settings(max_examples=30)
@given(
    risks=st.lists(
        st.sampled_from([RiskLevel.SAFE, RiskLevel.REGENERABLE, RiskLevel.CAUTION, RiskLevel.PROTECTED]),
        min_size=0,
        max_size=20,
    )
)
def test_property_filter_by_max_risk_monotonic(risks: list[RiskLevel]) -> None:
    """Filtering by stricter max_risk always produces a subset of looser max_risk."""
    now = datetime.now(tz=timezone.utc)
    items = [
        ScanResult(
            path=Path(f"/tmp/p{i}"),
            size_bytes=100,
            folder_type=FolderType.PYCACHE,
            modified_time=now,
            risk_level=risk,
        )
        for i, risk in enumerate(risks)
    ]
    safe_only = filter_by_max_risk(items, RiskLevel.SAFE)
    regen_and_below = filter_by_max_risk(items, RiskLevel.REGENERABLE)
    caution_and_below = filter_by_max_risk(items, RiskLevel.CAUTION)

    assert len(safe_only) <= len(regen_and_below) <= len(caution_and_below) <= len(items)
    assert all(i.risk_level != RiskLevel.PROTECTED for i in caution_and_below)
