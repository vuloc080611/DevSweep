---
name: devsweep
description: Free up disk space on a developer machine without losing work. Use when the disk is full, when the user asks what is taking space, or wants to clean node_modules, build output, caches, old agent worktrees, Docker, WSL or Xcode data. Makes a reviewable plan; the user runs the cleanup.
---

# Free disk space with DevSweep

You find and explain. The user decides and removes. DevSweep refuses to remove anything from an
agent's shell, so do not look for a way around that.

Run it with `devsweep`, or `uvx --from devsweep-cli devsweep` when it is not installed.

## Look

| Question | Command |
| --- | --- |
| What can go in these projects? | `devsweep plan <folder> --json` |
| What did AI tools leave behind? | `devsweep ai scan <folder> --json` |
| What do Docker, WSL, Xcode or snap keep? | `devsweep reclaim --json` |
| Why is this folder kept, or not? | `devsweep rules --explain <path>` |

## Propose

1. Save the plan: `devsweep plan <folder> -o devsweep-plan.json`. It removes nothing.
2. Read the entries. Drop what the current task still needs, by deleting it from `items`.
   Never add entries.
3. Tell the user the total size, the largest entries, and anything whose `rebuild` is null or whose
   `risk` is `caution`.
4. Give the user these commands to run themselves:

```
devsweep apply devsweep-plan.json   # moves the folders to a holding area
devsweep undo                       # puts them back
devsweep purge                      # deletes them for good and frees the space
```

## Do not

- Run `apply`, `clean`, `purge` or `ai clean`, or set `DEVSWEEP_ALLOW_AGENT`.
- Delete the folders with `rm`, `Remove-Item` or similar because DevSweep declined to.
- Say that space was freed before the user has run `purge`.
