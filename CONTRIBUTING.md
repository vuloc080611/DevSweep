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

> **Tip:** set `DEVSWEEP_HOME` to an empty folder while you try things out, so that your own history and holding area stay separate.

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
- Keep JSON keys backward compatible across machine-readable outputs; update `devsweep/schema.py` when adding schema properties.
- Never touch real user files in tests — always use `pytest`'s `tmp_path` fixture and mock external CLIs (`docker`, `ollama`, `shutil.rmtree`).
- A folder was deleted that should have stayed? Add it to `tests/test_traps.py` first, then fix the rule.
- Every check fails closed: when Git, the file system or a process list gives no answer, keep the folder.
- Anything that moves or deletes calls `stop_if_agent` before it starts.
- Preserve all safety checks in `devsweep/cleaner.py` and `devsweep/scanner.py` (protected paths, allowed scope containment, active venv guard, git-tracked guard, symlink/junction guards).

## Pull Requests & Commits

- Use clear Conventional Commit messages (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`).
- Ensure `pytest`, `ruff check devsweep tests`, and `mypy devsweep` all pass cleanly before opening a pull request.

## Releasing

1. Set the version in `pyproject.toml` and `devsweep/__init__.py`, and date the changelog entry.
2. Publish a GitHub release named after the tag (`v2.0.0`). The release workflow tests, builds and uploads to PyPI.
3. Run `python scripts/sync_packaging.py --version 2.0.0` and open a pull request. CI then installs the release with Scoop and with Homebrew.

This repository is its own bucket and tap:

```bash
scoop bucket add devsweep https://github.com/vuloc080611/DevSweep
scoop install devsweep

brew tap vuloc080611/devsweep https://github.com/vuloc080611/DevSweep
brew install devsweep
```
