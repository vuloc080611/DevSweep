"""Unit and integration tests for `.devsweepignore` and ignore precedence rules."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from devsweep.cli import app
from devsweep.ignore import (
    DEFAULT_IGNORE_PATTERNS,
    IgnoreMatcher,
    build_ignore_matcher,
    compile_ignore_rule,
    discover_ignore_files,
    load_ignore_file,
    parse_ignore_lines,
)
from devsweep.scanner import scan_directory, scan_paths

runner = CliRunner()


def test_parse_ignore_lines_comments_blanks_and_escapes() -> None:
    """Verify comments, blank lines, and escaped leading markers parse properly."""
    lines = [
        "",
        "   # full line comment",
        "vendor/",
        "!important_vendor/",
        r"\#literal_hash",
        "apps/**/legacy",
    ]
    rules = parse_ignore_lines(lines)
    assert len(rules) == 4
    assert rules[0].dir_only is True
    assert rules[1].negated is True
    assert rules[2].matches("#literal_hash") is True
    assert rules[3].matches("apps/legacy") is True
    assert rules[3].matches("apps/a/b/legacy") is True


def test_compile_ignore_rule_anchored_vs_unanchored() -> None:
    """Verify anchored `/build` matches root only while `build` matches any depth."""
    anchored = compile_ignore_rule("/build")
    unanchored = compile_ignore_rule("build")
    assert anchored is not None and unanchored is not None

    assert anchored.matches("build") is True
    assert anchored.matches("packages/app/build") is False

    assert unanchored.matches("build") is True
    assert unanchored.matches("packages/app/build") is True


def test_ignore_matcher_three_tier_precedence() -> None:
    """Verify priority order: CLI exclude > .devsweepignore > default ignore."""
    file_rules = parse_ignore_lines(
        [
            "!.vscode",  # override default ignore
            "legacy/*",
            "*backup*",
            "!keep_backup",  # override earlier file rule
        ]
    )
    matcher = IgnoreMatcher(
        cli_excludes=["keep_backup", "custom_cli"],
        file_rules=file_rules,
        default_patterns=DEFAULT_IGNORE_PATTERNS,
        use_defaults=True,
    )

    # Default ignore applies when untouched
    assert matcher.is_ignored(".git") is True
    assert matcher.is_ignored(".idea") is True

    # .devsweepignore negation overrides default ignore
    assert matcher.is_ignored(".vscode") is False

    # .devsweepignore patterns apply
    assert matcher.is_ignored("legacy/dist") is True
    assert matcher.is_ignored("old_backup") is True

    # CLI exclude overrides .devsweepignore negation (`!keep_backup`)
    assert matcher.is_ignored("keep_backup") is True
    assert matcher.is_ignored("custom_cli") is True


@pytest.mark.bare_names
def test_scan_directory_auto_loads_devsweepignore(tmp_path: Path) -> None:
    """Verify scan_directory automatically applies `.devsweepignore` in scan root."""
    (tmp_path / ".devsweepignore").write_text(
        "# Ignore archived projects and root dist only\n"
        "archive/\n"
        "/dist\n"
        "*.bak\n"
        "!keep.bak\n",
        encoding="utf-8",
    )

    root_dist = tmp_path / "dist"
    app_dist = tmp_path / "app" / "dist"
    archived_nm = tmp_path / "archive" / "node_modules"
    ignored_bak = tmp_path / "old.bak" / "build"
    kept_bak = tmp_path / "keep.bak" / "build"

    for p in (root_dist, app_dist, archived_nm, ignored_bak, kept_bak):
        p.mkdir(parents=True)

    results = scan_directory(tmp_path)
    assert {r.path for r in results} == {app_dist, kept_bak}

    # CLI --exclude takes highest priority over `!keep.bak` in `.devsweepignore`
    cli_override = scan_directory(tmp_path, exclude_patterns=["keep.bak"])
    assert {r.path for r in cli_override} == {app_dist}


@pytest.mark.bare_names
def test_custom_ignore_file_and_errors(tmp_path: Path) -> None:
    """Verify `--ignore-file` overrides auto-discovered `.devsweepignore` and errors cleanly."""
    (tmp_path / ".devsweepignore").write_text("app_a/\n", encoding="utf-8")
    custom_ignore = tmp_path / "custom.ignore"
    custom_ignore.write_text("app_b/\n", encoding="utf-8")

    nm_a = tmp_path / "app_a" / "node_modules"
    nm_b = tmp_path / "app_b" / "node_modules"
    nm_a.mkdir(parents=True)
    nm_b.mkdir(parents=True)

    # With explicit custom ignore file, `.devsweepignore` is bypassed in favor of custom file
    results = scan_directory(tmp_path, ignore_file=custom_ignore)
    assert [r.path for r in results] == [nm_a]

    assert discover_ignore_files(tmp_path, explicit_ignore_file=custom_ignore) == [
        custom_ignore.resolve()
    ]

    with pytest.raises(FileNotFoundError):
        load_ignore_file(tmp_path / "nonexistent.ignore")

    with pytest.raises(IsADirectoryError):
        load_ignore_file(tmp_path)


@pytest.mark.bare_names
def test_build_ignore_matcher_cwd_and_smart_home_ignore(tmp_path: Path) -> None:
    """Verify nested CWD `.devsweepignore` and home `.devsweepignore` work with scan_paths."""
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    (fake_home / ".devsweepignore").write_text("Desktop/\n", encoding="utf-8")
    desktop_nm = fake_home / "Desktop" / "node_modules"
    proj_nm = fake_home / "Projects" / "node_modules"
    desktop_nm.mkdir(parents=True)
    proj_nm.mkdir(parents=True)

    results = scan_paths([fake_home], smart_home=True, home_dir=fake_home)
    assert [r.path for r in results] == [proj_nm]

    sub = fake_home / "Projects"
    matcher = build_ignore_matcher(sub, cwd=fake_home)
    assert matcher.is_ignored("Desktop") is True


@pytest.mark.bare_names
def test_cli_ignore_file_option(tmp_path: Path) -> None:
    """Verify CLI `--ignore-file` works for scan/clean and reports missing files cleanly."""
    custom_file = tmp_path / "my.ignore"
    custom_file.write_text("ignored_app/\n", encoding="utf-8")
    kept = tmp_path / "kept_app" / "node_modules"
    ignored = tmp_path / "ignored_app" / "node_modules"
    kept.mkdir(parents=True)
    ignored.mkdir(parents=True)

    scan_res = runner.invoke(
        app,
        ["scan", str(tmp_path), "--ignore-file", str(custom_file)],
    )
    assert scan_res.exit_code == 0
    assert "Folders found: 1" in scan_res.stdout
    assert "kept_app" in scan_res.stdout
    assert "ignored_app" not in scan_res.stdout

    missing_res = runner.invoke(
        app,
        ["scan", str(tmp_path), "--ignore-file", str(tmp_path / "missing.ignore")],
    )
    assert missing_res.exit_code == 1
    assert "Error" in missing_res.stdout
