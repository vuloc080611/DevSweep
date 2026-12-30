# DevSweep Python SDK & Plugin Guide

DevSweep ships with a **PEP 561 typed (`py.typed`) Python SDK** and a modular **Provider & Plugin Architecture** so you can integrate disk auditing, risk classification, recommendations, safe cleanup, or custom ecosystem providers directly into your own tools and CI scripts.

## Installation

```bash
pip install devsweep-cli
```

---

## 1. Scan & Risk Classification

```python
from pathlib import Path
import devsweep

results = devsweep.scan_paths([Path("~/projects").expanduser()], skip_dirty=True)

# Filter to only SAFE (zero-effort regenerable) caches
safe_items = devsweep.filter_by_max_risk(results, devsweep.RiskLevel.SAFE)

for item in safe_items:
    assessment = devsweep.classify_risk(item)
    print(f"[{assessment.level.value.upper()}] {item.path} ({item.size_bytes:,} B) — {assessment.reason}")
```

---

## 2. Rule-Based Recommendations & Audit History

```python
from pathlib import Path
import devsweep

projects = devsweep.scan_paths([Path("~/projects").expanduser()])
caches = devsweep.scan_global_caches()

# Deterministic, explainable cleanup recommendations
rec_summary = devsweep.build_cleanup_recommendations(
    project_items=projects,
    global_items=caches,
    stale_days=30,
)
for rec in rec_summary.items:
    print(f"{rec.action.upper():6s} | {rec.risk_level.value:11s} | {rec.title} ({rec.size_bytes:,} B)")

# Snapshot & compare historical disk growth
current = devsweep.build_audit_snapshot(project_items=projects, global_items=caches)
previous_list = devsweep.load_audit_snapshots()
if previous_list:
    diff = devsweep.compare_audit_snapshots(previous_list[-1], current)
    print("Total delta (bytes):", diff.total_delta_bytes)
devsweep.record_audit_snapshot(current)
```

---

## 3. Safe Cleanup & Transaction History

`delete_folders` moves folders to the holding area unless you say otherwise, so you can put them back. Pass `mode=devsweep.CleanMode.TRASH` or `CleanMode.PERMANENT` to change that. Every path passes the same checks as in `devsweep clean`; a folder that fails one ends up in `result.skipped` with the reason.

```python
from pathlib import Path
import devsweep

items = devsweep.scan_paths([Path("~/projects").expanduser()])
safe_paths = [i.path for i in devsweep.filter_by_max_risk(items, devsweep.RiskLevel.SAFE)]

preview = devsweep.delete_folders(safe_paths, dry_run=True)
print("Would move:", len(preview.skipped))

result = devsweep.delete_folders(safe_paths, allowed_roots=[Path("~/projects").expanduser()])
print("Moved aside:", result.freed_bytes, "bytes as", result.hold_id)

hold = devsweep.find_hold(result.hold_id)
if hold is not None:
    devsweep.restore_hold(hold)      # put everything back, or
    # devsweep.purge_holds([hold])   # delete it and measure the space

# Inspect previous cleanup transactions
for entry in devsweep.load_history()[:5]:
    print(entry.cleanup_id, entry.status, entry.freed_bytes)
```

---

## 4. Rule Introspection & Read-Only Schedules

```python
from pathlib import Path
import devsweep

# Explain why DevSweep matches a directory
rule = devsweep.explain_directory_rule("node_modules")
if rule is not None:
    print(rule.name, rule.risk_level.value, rule.risk_reason)

# Ask about one real folder: same checks as a scan
verdict = devsweep.explain_path(Path("web/dist"))
print(verdict.headline, *verdict.details, sep="\n")

# Generate a safe, read-only OS schedule snippet (never deletes files)
platform_name, snippet = devsweep.generate_schedule_snippet(
    Path("~/projects").expanduser(),
    platform="auto",
    cadence="weekly",
)
print(f"Platform: {platform_name}\n{snippet}")
```

---

## 5. Provider Architecture & Third-Party Plugins

Built-in providers (`projects`, `global_caches`, `docker`, `ollama`, `huggingface`) all share the `CleanupProvider` protocol and are managed by `ProviderRegistry`:

```python
from collections.abc import Sequence
from pathlib import Path
import devsweep

class UnityCacheProvider(devsweep.BaseCleanupProvider):
    name = "unity"
    description = "Unity Library/Temp build caches"

    def discover(self, *, paths: Sequence[Path] | None = None) -> list[devsweep.ProviderTarget]:
        targets: list[devsweep.ProviderTarget] = []
        for root in paths or [Path.cwd()]:
            lib = root / "Library"
            if lib.is_dir() and (root / "ProjectSettings").is_dir():
                targets.append(
                    devsweep.ProviderTarget(
                        provider=self.name,
                        identifier=str(lib),
                        name="Library",
                        category="unity",
                        size_bytes=0,
                        risk=devsweep.RiskAssessment(
                            level=devsweep.RiskLevel.REGENERABLE,
                            reason="Unity regenerates Library/ on next editor open.",
                            recommended_action="Move to Trash",
                        ),
                        restorable=True,
                    )
                )
        return targets

    def cleanup(
        self,
        target: devsweep.ProviderTarget,
        *,
        use_trash: bool = True,
        dry_run: bool = True,
    ) -> devsweep.ProviderCleanupResult:
        return devsweep.ProviderCleanupResult(
            target=target,
            success=True,
            freed_bytes=target.size_bytes,
            action="dry_run" if dry_run else ("trash" if use_trash else "permanent"),
        )

registry = devsweep.create_default_registry(load_plugins=True)
registry.register(UnityCacheProvider())
```

### Distributing a Plugin Package

Publish your provider as a normal Python package and declare an entry point under the `devsweep.providers` group in `pyproject.toml`:

```toml
[project.entry-points."devsweep.providers"]
unity = "my_devsweep_unity:UnityCacheProvider"
```

Once installed in the same environment, `devsweep providers` and `create_default_registry(load_plugins=True)` will automatically discover and register it.

---

## 6. Error Handling & Standardized Exit Codes

```python
from pathlib import Path
import devsweep

try:
    cfg = devsweep.validate_config_file(Path("devsweep.toml"))
except devsweep.ConfigValidationError as exc:
    print("Invalid config:", exc.errors)
```

| `ExitCode` | Value | Meaning |
| :--- | :---: | :--- |
| `ExitCode.SUCCESS` | `0` | Completed successfully |
| `ExitCode.ERROR` | `1` | Runtime or validation error |
| `ExitCode.USAGE_ERROR` | `2` | Invalid CLI flag or argument combination |
| `ExitCode.CONFIG_ERROR` | `3` | Invalid `devsweep.toml` syntax or schema |
| `ExitCode.EXTERNAL_TOOL_ERROR` | `4` | External tool unavailable (e.g. Ollama / Docker) |
| `ExitCode.PARTIAL_SUCCESS` | `5` | Partial cleanup failure (some items succeeded, others failed) |
| `ExitCode.THRESHOLD_EXCEEDED` | `10` | Disk budget exceeded in `devsweep check --fail` |
