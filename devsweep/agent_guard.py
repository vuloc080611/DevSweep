"""AI agents may look and plan. Removing files is left to a person.

Coding agents mark the shells they open with an environment variable. When one is present, commands
that remove something stop and hand the decision back. This is a seat belt for a cooperative agent,
not a sandbox: a process that wants to delete files does not need DevSweep.
"""

from __future__ import annotations

import os

from devsweep.i18n import t

ALLOW_VAR = "DEVSWEEP_ALLOW_AGENT"
AGENT_ENV_VARS: tuple[str, ...] = (
    "CLAUDECODE",
    "CURSOR_AGENT",
    "CODEX_SANDBOX",
    "CODEX_THREAD_ID",
    "CODEX_CI",
    "GEMINI_CLI",
    "ANTIGRAVITY_AGENT",
    "COPILOT_CLI",
    "QWEN_CODE",
    "AUGMENT_AGENT",
    "CLINE_ACTIVE",
    "ROO_ACTIVE",
    "OPENCODE",
    "OPENCODE_CLIENT",
    "AI_AGENT",
)


def running_agent() -> str | None:
    """Return the variable that gives away an agent's shell, or None."""
    if os.environ.get(ALLOW_VAR) == "1":
        return None
    return next((name for name in AGENT_ENV_VARS if os.environ.get(name)), None)


def agent_refusal() -> str | None:
    """Return the message to show instead of removing files, or None when a person is in charge."""
    found = running_agent()
    return None if found is None else t("agent.refused", variable=found, allow=ALLOW_VAR)
