# Contributing to DevSweep

Thank you for your interest in contributing to **DevSweep**!

## Development Setup

1. Fork and clone the repository:
   ```bash
   git clone https://github.com/vuloc080611/DevSweep.git
   cd DevSweep
   ```
2. Create a virtual environment and install in editable mode with dev dependencies:
   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .venv\Scripts\Activate.ps1
   # macOS / Linux:
   source .venv/bin/activate

   pip install -e ".[dev]"
   ```

> **Note:** As of DevSweep v1.0.0, the **Active Virtualenv Guard** automatically protects your currently activated `.venv` from accidental deletion! Still, always pass `--dry-run` when testing destructive commands locally.

## Running Tests & Quality Checks

```bash
# Run the full test suite with coverage
pytest -v --cov=devsweep --cov-report=term-missing

# Lint and strict type check
ruff check devsweep tests
mypy devsweep

# Validate local config & environment diagnostics
devsweep config validate
devsweep doctor
```

## Coding & Safety Guidelines

- Maintain full Python 3.10+ strict type hints (`mypy --strict` passes with 0 errors) and PEP 561 `py.typed` compatibility.
- Keep `"schema_version": "1.0"` and backward-compatible JSON keys across machine-readable outputs; update `devsweep/schema.py` when adding schema properties.
- Never touch real user files in tests — always use `pytest`'s `tmp_path` fixture and mock external CLIs (`docker`, `ollama`, `shutil.rmtree`).
- Preserve all safety checks in `devsweep/cleaner.py` and `devsweep/scanner.py` (protected paths, allowed scope containment, active venv guard, git-tracked guard, symlink/junction guards).

## Pull Requests & Commits

- Use clear Conventional Commit messages (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`).
- Ensure `pytest`, `ruff check devsweep tests`, and `mypy devsweep` all pass cleanly before opening a pull request.
