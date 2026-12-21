"""Tests for DevSweep v1.3 extensibility: Provider Architecture, Rules, Schedule, and GitHub Action."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

import devsweep
from devsweep.cli import app
from devsweep.models import CustomRule, RiskAssessment, RiskLevel
from devsweep.providers import (
    PLUGIN_ENTRY_POINT_GROUP,
    BaseCleanupProvider,
    CleanupProvider,
    ProjectArtifactsProvider,
    ProviderCleanupResult,
    ProviderRegistry,
    ProviderTarget,
    create_default_registry,
)
from devsweep.rules import explain_directory_rule, list_active_rules
from devsweep.schedule import generate_schedule_snippet

runner = CliRunner()


class _DummyProvider(BaseCleanupProvider):
    name = "dummy"
    description = "Dummy test provider"

    def discover(self, *, paths: Sequence[Path] | None = None) -> list[ProviderTarget]:
        del paths
        return [
            ProviderTarget(
                provider=self.name,
                identifier="dummy://cache-1",
                name="cache-1",
                category="dummy",
                size_bytes=2048,
                risk=RiskAssessment(
                    level=RiskLevel.SAFE,
                    reason="Dummy transient cache.",
                    recommended_action="Clean safely",
                ),
                restorable=True,
            )
        ]

    def cleanup(
        self,
        target: ProviderTarget,
        *,
        use_trash: bool = True,
        dry_run: bool = True,
    ) -> ProviderCleanupResult:
        return ProviderCleanupResult(
            target=target,
            success=True,
            freed_bytes=target.size_bytes,
            action="dry_run" if dry_run else ("trash" if use_trash else "permanent"),
        )


def test_provider_registry_lifecycle_and_builtins() -> None:
    registry = create_default_registry(load_plugins=False)
    names = [p.name for p in registry.list_providers()]
    assert names == ["projects", "global_caches", "docker", "ollama", "huggingface"]

    dummy = _DummyProvider()
    assert isinstance(dummy, CleanupProvider)
    registry.register(dummy)
    assert registry.get("DUMMY") is dummy

    with pytest.raises(ValueError, match="already registered"):
        registry.register(dummy)

    registry.register(dummy, replace=True)
    discovered = registry.discover_all(provider_names=["dummy"])
    assert len(discovered) == 1
    assert discovered[0].identifier == "dummy://cache-1"

    assert registry.unregister("dummy") is True
    assert registry.unregister("dummy") is False

    with pytest.raises(KeyError, match="Unknown provider"):
        registry.discover_all(provider_names=["nonexistent"])


def test_provider_entry_point_discovery_and_fault_tolerance() -> None:
    valid_ep = MagicMock()
    valid_ep.name = "dummy_plugin"
    valid_ep.load.return_value = _DummyProvider

    broken_ep = MagicMock()
    broken_ep.name = "broken_plugin"
    broken_ep.load.side_effect = RuntimeError("boom")

    non_provider_ep = MagicMock()
    non_provider_ep.name = "bad_type"
    non_provider_ep.load.return_value = object()

    registry = ProviderRegistry()
    with patch(
        "devsweep.providers.registry.importlib.metadata.entry_points",
        return_value=[valid_ep, broken_ep, non_provider_ep],
    ) as mock_eps:
        loaded = registry.load_entry_points()

    mock_eps.assert_called_once_with(group=PLUGIN_ENTRY_POINT_GROUP)
    assert loaded == ["dummy"]
    assert registry.get("dummy") is not None


def test_project_artifacts_provider_discover_and_dry_run(tmp_path: Path) -> None:
    proj = tmp_path / "demo_app"
    cache = proj / "__pycache__"
    cache.mkdir(parents=True)
    (cache / "mod.pyc").write_bytes(b"12345678")

    provider = ProjectArtifactsProvider()
    targets = provider.discover(paths=[tmp_path])
    assert len(targets) == 1
    assert targets[0].provider == "projects"
    assert targets[0].risk.level == RiskLevel.SAFE

    outcome = provider.cleanup(targets[0], dry_run=True, use_trash=True)
    assert outcome.success is True
    assert outcome.action == "dry_run"
    assert cache.exists()


def test_rules_introspection_and_explainability() -> None:
    custom = CustomRule(
        name="unity",
        dirs=("Library", "Temp"),
        markers=("ProjectSettings",),
        risk=RiskLevel.REGENERABLE,
    )
    all_rules = list_active_rules(custom_rules=[custom])
    assert len(all_rules) >= 35
    assert any(r.name == "unity" and r.source == "custom" for r in all_rules)

    custom_only = list_active_rules(custom_rules=[custom], custom_only=True)
    assert len(custom_only) == 1
    assert custom_only[0].name == "unity"

    node_rule = explain_directory_rule("node_modules")
    assert node_rule is not None
    assert node_rule.risk_level == RiskLevel.REGENERABLE

    env_rule = explain_directory_rule(".env")
    assert env_rule is not None
    assert "pyvenv.cfg" in env_rule.markers

    unity_rule = explain_directory_rule("Library", custom_rules=[custom])
    assert unity_rule is not None
    assert unity_rule.source == "custom"

    assert explain_directory_rule("definitely_not_a_rule_dir") is None


@pytest.mark.parametrize("platform", ["windows", "macos", "linux", "cron"])
@pytest.mark.parametrize("cadence", ["daily", "weekly"])
def test_schedule_generator_is_strictly_read_only(
    tmp_path: Path, platform: str, cadence: str
) -> None:
    resolved, snippet = generate_schedule_snippet(
        tmp_path,
        platform=platform,  # type: ignore[arg-type]
        cadence=cadence,  # type: ignore[arg-type]
    )
    assert resolved == platform
    assert "devsweep audit" in snippet
    assert "devsweep clean" not in snippet

    _, budget_snippet = generate_schedule_snippet(
        tmp_path,
        platform=platform,  # type: ignore[arg-type]
        cadence=cadence,  # type: ignore[arg-type]
        warn_above="5GB",
    )
    assert "devsweep check" in budget_snippet
    assert "--warn-above 5GB" in budget_snippet
    assert "devsweep clean" not in budget_snippet


def test_cli_rules_providers_and_schedule(tmp_path: Path) -> None:
    res_rules = runner.invoke(app, ["rules", "--explain", "node_modules", "--json"])
    assert res_rules.exit_code == 0
    payload = json.loads(res_rules.stdout)
    assert payload["matched"] is True
    assert payload["rule"]["name"] == "node_modules"

    res_providers = runner.invoke(app, ["providers", "--json"])
    assert res_providers.exit_code == 0
    prov_payload = json.loads(res_providers.stdout)
    assert prov_payload["count"] >= 5
    assert any(p["name"] == "projects" for p in prov_payload["providers"])

    res_sched = runner.invoke(
        app,
        ["schedule", str(tmp_path), "--platform", "cron", "--cadence", "daily", "--no-color"],
    )
    assert res_sched.exit_code == 0
    assert "0 9 * * *" in res_sched.stdout
    assert "devsweep audit" in res_sched.stdout

    bad_cadence = runner.invoke(app, ["schedule", "--cadence", "hourly"])
    assert bad_cadence.exit_code == 2


def test_sdk_v1_3_exports_and_github_action_manifest() -> None:
    for sym in (
        "CleanupProvider",
        "BaseCleanupProvider",
        "ProviderRegistry",
        "create_default_registry",
        "list_active_rules",
        "explain_directory_rule",
        "generate_schedule_snippet",
    ):
        assert hasattr(devsweep, sym)

    action_path = Path(__file__).resolve().parent.parent / "action.yml"
    content = action_path.read_text(encoding="utf-8")
    assert 'using: "composite"' in content
    assert "total_reclaimable_bytes" in content
    assert "total_reclaimable_human" in content
    assert "GITHUB_STEP_SUMMARY" in content
