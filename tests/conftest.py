"""Shared pytest fixtures ensuring deterministic terminal behavior across CI and local runs."""

from pathlib import Path

import pytest

from devsweep import scanner
from devsweep.agent_guard import AGENT_ENV_VARS


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "bare_names: the test builds folders without project files because it is about traversal, "
        "filters or output, not about how DevSweep recognises a project.",
    )


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> None:
    """Keep tests independent of CI colours, the user's language, their own data, and AI agents."""
    for var in ("FORCE_COLOR", "CLICOLOR_FORCE", "NO_COLOR", *AGENT_ENV_VARS):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DEVSWEEP_LANG", "en")
    monkeypatch.setenv("DEVSWEEP_HOME", str(tmp_path_factory.mktemp("devsweep-state")))


@pytest.fixture(autouse=True)
def _accept_bare_names(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.node.get_closest_marker("bare_names") is None:
        return
    always = scanner._ALWAYS_MARKER_REQUIRED
    real = scanner.has_sibling_marker

    def lenient(folder_path: Path, patterns: tuple[str, ...]) -> bool:
        return folder_path.name not in always or real(folder_path, patterns)

    monkeypatch.setattr(scanner, "has_sibling_marker", lenient)
    monkeypatch.setattr(scanner, "_has_virtualenv_marker", lambda path: path.name != ".env")
