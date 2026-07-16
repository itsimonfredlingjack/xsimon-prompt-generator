"""Domain errors for the xsimon CLI."""

from __future__ import annotations


class XsimonError(Exception):
    """Base error."""

    exit_code: int = 1

    def __init__(self, message: str, *, exit_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        if exit_code is not None:
            self.exit_code = exit_code


class ConfigError(XsimonError):
    """Invalid configuration."""

    exit_code = 2


class ServerOfflineError(XsimonError):
    """Local llama.cpp server is unreachable."""

    exit_code = 3


class ServerLoadingError(XsimonError):
    """Server is up but the model is still loading."""

    exit_code = 4


class HttpError(XsimonError):
    """Unexpected HTTP failure from the model server."""

    exit_code = 5

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        exit_code: int | None = None,
    ) -> None:
        super().__init__(message, exit_code=exit_code)
        self.status_code = status_code


class EmptyResponseError(XsimonError):
    """Model returned no text content."""

    exit_code = 6


class InterruptedError(XsimonError):
    """User cancelled with Ctrl-C."""

    exit_code = 130
