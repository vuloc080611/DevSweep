# DevSweep

[![CI](https://github.com/vuloc080611/DevSweep/actions/workflows/ci.yml/badge.svg)](https://github.com/vuloc080611/DevSweep/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/devsweep-cli.svg)](https://pypi.org/project/devsweep-cli/)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://github.com/vuloc080611/DevSweep/blob/main/LICENSE)

**Get your drive back without losing work: plan, apply, undo.** For Windows, macOS and Linux.

[Tiếng Việt](https://github.com/vuloc080611/DevSweep/blob/main/README.vi.md)

<p align="center">
  <img src="https://raw.githubusercontent.com/vuloc080611/DevSweep/main/assets/demo.gif" alt="devsweep plan lists folders with size, risk and the command to get each one back; apply moves them aside; undo brings them back; purge frees the space" width="820" />
</p>

```bash
uvx devsweep-cli plan ~/projects    # writes a list, removes nothing
uvx devsweep-cli apply              # moves those folders to a holding area
uvx devsweep-cli undo               # puts them back
uvx devsweep-cli purge              # deletes them for good
```

To keep it installed: `uv tool install devsweep-cli`, `pipx install devsweep-cli` or `pip install devsweep-cli`. The command is then `devsweep`.

<details>
<summary>Scoop and Homebrew</summary>

```bash
scoop bucket add devsweep https://github.com/vuloc080611/DevSweep
scoop install devsweep

brew tap vuloc080611/devsweep https://github.com/vuloc080611/DevSweep
brew install devsweep
```

</details>

## Why another cleaner

Deleting `node_modules` is easy. Knowing that a folder called `build` is not your novel is the hard part.

- **It recognises projects, not names.** `target/` goes only when `Cargo.toml` or `pom.xml` is next to it.
- **It looks inside.** A `dist/` with the only copy of a contract, a database or a signing key is locked, and you are told why.
- **It asks Git.** Tracked files and work you have not committed stay. If Git does not answer, nothing is touched.
- **You can go back.** Cleaning moves folders aside on the same drive, which is instant. `undo` returns them exactly as they were.
- **It does not flatter itself.** Files that pnpm or uv share between projects are not counted, and "freed" is measured on the drive.

These promises are tests: [more than 40 look-alike folders](https://github.com/vuloc080611/DevSweep/blob/main/tests/test_traps.py) must survive the loosest settings on all three systems before a release.

## Clean up after AI agents

```bash
devsweep ai
```

Claude Code, Cursor, Codex and others work in separate Git worktrees, each with its own `node_modules`, and rarely remove them. DevSweep finds them and offers only those where nothing would be lost: no uncommitted or hidden changes, no commits outside a branch, no `.env` that differs from yours, not used today. The branch always stays.

It also shows how much Cursor, Claude Code, Codex, Gemini, Ollama and others keep. Chats are never removed. The one file it offers to move is `state.vscdb.backup`, which Cursor no longer updates.

**Let your agent do the looking.** Install the skill, then ask "my disk is full, what can go?"

```bash
npx skills add vuloc080611/DevSweep          # or: devsweep ai skill --install .claude/skills
```

The agent writes a plan and explains it. DevSweep refuses to remove anything from an agent's shell, so `apply` is yours to run.

## Space that never comes back by itself

```bash
devsweep reclaim
```

| System | What it measures |
| :-- | :-- |
| Windows | Docker Desktop and WSL disk files, which grow and never shrink |
| macOS | Simulator runtimes, device symbols, the real size of `Docker.raw` |
| Linux | Docker images hidden since the containerd switch, container logs, old snap revisions, the journal |

It changes nothing. You get the exact commands, in order, with what to back up first.

## Everything else

```bash
devsweep audit ~              # where the space went, with history
devsweep tui --all            # projects, caches, Docker and models in one screen
devsweep rules --explain ./x  # why this folder would go, or stay
devsweep global clean -i      # npm, pip, Gradle, Cargo, browser and model caches
devsweep docker clean -i      # unused images, containers and build cache
devsweep check . --warn-above 5GB --fail   # for CI
```

48 kinds of folders across JavaScript, Python, Rust, Java, .NET, mobile, games and infrastructure, plus your own rules. The [guide](https://github.com/vuloc080611/DevSweep/blob/main/docs/GUIDE.md) covers configuration, reports, exit codes and the GitHub Action. The [SDK page](https://github.com/vuloc080611/DevSweep/blob/main/docs/SDK.md) covers Python and plugins.

DevSweep makes no network requests, collects nothing, and never deletes on a schedule.

## When something else fits better

- Only `node_modules`, and you want to pick them by hand: [npkill](https://github.com/voidcosmos/npkill).
- One small, very fast binary for many project types: [kondo](https://github.com/tbillington/kondo).
- Docker alone: `docker system prune`.

## Upgrading from 1.x

`clean` no longer deletes by default. It moves folders to the holding area, so run `devsweep purge` to free the space, or pass `--permanent` in scripts. `dist`, `build` and `out` now need `--max-risk caution`. The [changelog](https://github.com/vuloc080611/DevSweep/blob/main/CHANGELOG.md) has the rest.

## Help out

Found a folder that DevSweep should have kept, or should have found? [Open an issue](https://github.com/vuloc080611/DevSweep/issues) with its path and the files next to it. That is the most useful report there is. See [CONTRIBUTING.md](https://github.com/vuloc080611/DevSweep/blob/main/CONTRIBUTING.md), and [SECURITY.md](https://github.com/vuloc080611/DevSweep/blob/main/SECURITY.md) for anything that could delete the wrong thing.

[MIT](https://github.com/vuloc080611/DevSweep/blob/main/LICENSE)
