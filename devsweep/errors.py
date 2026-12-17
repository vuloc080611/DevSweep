"""Standardized DevSweep CLI exit codes and domain exception hierarchy."""

from enum import IntEnum


class ExitCode(IntEnum):
    """Predictable, documented process exit codes for DevSweep v1.0+."""

    SUCCESS = 0
    ERROR = 1
    USAGE_ERROR = 2
    CONFIG_ERROR = 3
    EXTERNAL_TOOL_ERROR = 4
    PARTIAL_SUCCESS = 5
    THRESHOLD_EXCEEDED = 10


class DevSweepError(Exception):
    """Base exception for recoverable DevSweep application errors."""

    exit_code: ExitCode = ExitCode.ERROR

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


class ConfigValidationError(DevSweepError):
    """Raised when a `devsweep.toml` configuration file has invalid syntax or schema."""

    exit_code: ExitCode = ExitCode.CONFIG_ERROR

    def __init__(
        self,
        message: str,
        *,
        errors: list[str] | None = None,
        hint: str | None = None,
    ) -> None:
        super().__init__(message, hint=hint)
        self.errors = errors if errors is not None else [message]
