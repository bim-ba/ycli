"""Human-facing formatting for errors that reach the CLI entry point.

Kept as a pure function so the message/hint logic is unit-testable; the console
entry point (``ycli.cli.app.main``) is a thin, coverage-excluded wrapper that
prints the result and exits. Fatal cases get a concrete next step: an expired/rejected
credential (:class:`YandexAuthError`), a *missing* credential — the first-run case, where
pydantic raises a ``ValidationError`` for the unset env vars and we route the user to
``ycli auth login`` instead of dumping a validation dump — a 404 and a 429. :func:`exit_code_for`
is the one mapping from an error to the process exit status (see :class:`ExitCode`), and the
``kind`` a JSON format prints is that status's name.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypeGuard

import typer
from pydantic import ValidationError

# Typer exports no Click error base; a typer bump that moves it fails the CLI tests.
from typer._click.exceptions import ClickException

from ycli.cli.exit_codes import ExitCode
from ycli.settings import (
    AppConfig,
    Credentials,
    ProfileError,
    missing_credentials,
)
from ycli.yandex.errors import (
    YandexAuthError,
    YandexConnectionError,
    YandexInvalidRequestError,
    YandexNotConfiguredError,
    YandexNotFoundError,
    YandexRateLimitError,
    YandexServerError,
    YandexStaleContinuationError,
    YandexTimeoutError,
    next_step,
)
from ycli.yandex.models import field_error

_SETTINGS_TITLES = frozenset({AppConfig.__name__, Credentials.__name__})


@dataclass(frozen=True, slots=True)
class CLIError:
    """A fatal CLI error as a format prints it: its text, or the parts of the JSON envelope."""

    code: ExitCode
    message: str
    hint: str | None
    text: str

    @property
    def kind(self) -> str:
        """The ``kind`` of the JSON envelope: the name of :attr:`code`."""
        return self.code.kind


def stated(code: ExitCode, message: str, hint: str | None = None) -> CLIError:
    """An error the CLI says in one line of its own: what failed, then what to do.

    Args:
        code: The exit status it ends with.
        message: What failed.
        hint: The next step, if there is one.

    Returns:
        The error, its text the message and the hint on one line.

    Examples:
        >>> stated(ExitCode.USAGE, "DELETE /boards/7 — this deletes data.", "Pass --yes.").text
        'DELETE /boards/7 — this deletes data. Pass --yes.'
    """
    return CLIError(code, message, hint, f"{message} {hint}" if hint else message)


def describe_cli_error(exc: Exception) -> CLIError:
    """What a fatal CLI error says, with a next step where it helps.

    Args:
        exc: The fatal error.

    Returns:
        The error's exit code, message, hint and text.

    Examples:
        >>> error = describe_cli_error(YandexNotFoundError("404 Not Found", status=404))
        >>> error.kind, error.message, error.text.splitlines()[0]
        ('not_found', '404 Not Found', 'Error: 404 Not Found')
    """
    code = exit_code_for(exc)
    missing = missing_credentials(exc)
    if missing:
        message = (
            f"Not signed in — {', '.join(missing)} {'are' if len(missing) > 1 else 'is'} not set."
        )
        hint = (
            "Run `ycli auth login` to authenticate interactively, or export those environment "
            "variables yourself. Check status any time with `ycli auth status`."
        )
        return CLIError(code, message, hint, f"{message}\n\n{hint}")
    if _is_invalid_configuration(exc):
        message = "Invalid configuration:\n" + "\n".join(
            # A setting is named by its variable; the credentials' own error names them itself.
            f"  YCLI__{'__'.join(str(part) for part in error['loc']).upper()}: {error['msg']}"
            if exc.title == AppConfig.__name__
            else f"  {error['msg']}"
            for error in exc.errors()
        )
        return CLIError(code, message, None, message)
    if isinstance(exc, ProfileError):
        message = f"Invalid configuration:\n  {exc}"
        return CLIError(code, message, None, message)
    if isinstance(exc, ValidationError):
        message = "The request cannot be built:\n" + "\n".join(map(field_error, exc.errors()))
        return CLIError(code, message, None, message)
    if isinstance(exc, typer.Abort):  # a declined confirmation, or no answer to a prompt
        return CLIError(code, "Aborted.", None, "Aborted.")
    if isinstance(exc, ClickException):  # Click prints its own text; this is for a JSON format
        message, hint = exc.format_message(), _help_hint(exc)
    else:
        message, hint = str(exc) or type(exc).__name__, next_step(exc)
    text = f"Error: {message}" + (f"\nHint: {hint}" if hint else "")
    return CLIError(code, message, hint, text)


def _help_hint(exc: ClickException) -> str | None:
    """Click's own "Try '<command> --help' for help." line, where Click prints one.

    Click builds the line inside ``UsageError.show`` and returns it from nowhere, so it is
    spelled here, under the same condition: the error has a context whose command has help.
    """
    context = getattr(exc, "ctx", None)
    if context is None or context.command.get_help_option(context) is None:
        return None
    return f"Try '{context.command_path} {context.help_option_names[0]}' for help."


def format_cli_error(exc: Exception) -> str:
    """A single human-readable message for a fatal CLI error, with a next step where it helps."""
    return describe_cli_error(exc).text


def exit_code_for(exc: Exception) -> ExitCode:
    """The process exit status for a fatal error — the one mapping, documented in the README.

    Args:
        exc: The fatal error.

    Returns:
        The exit status for ``exc``.

    Examples:
        >>> exit_code_for(YandexNotFoundError("gone", status=404))
        <ExitCode.NOT_FOUND: 3>
        >>> exit_code_for(RuntimeError("boom"))
        <ExitCode.FAILURE: 1>
    """
    if isinstance(exc, ClickException):  # a command line Click rejects: its own code, 2 or 1
        return ExitCode(exc.exit_code) if exc.exit_code in ExitCode else ExitCode.FAILURE
    if missing_credentials(exc) or isinstance(exc, YandexAuthError):
        return ExitCode.AUTH
    # A bad setting, or a request the arguments given cannot build: nothing was sent.
    if isinstance(
        exc,
        (ValidationError, ProfileError, YandexInvalidRequestError, YandexNotConfiguredError),
    ):
        return ExitCode.USAGE
    if isinstance(exc, YandexStaleContinuationError):
        return ExitCode.STALE
    if isinstance(exc, YandexNotFoundError):
        return ExitCode.NOT_FOUND
    if isinstance(exc, YandexRateLimitError):
        return ExitCode.RATE_LIMITED
    if isinstance(exc, YandexServerError | YandexTimeoutError | YandexConnectionError):
        return ExitCode.TRANSIENT
    return ExitCode.FAILURE


def _is_invalid_configuration(exc: Exception) -> TypeGuard[ValidationError]:
    """Whether ``exc`` is the ``ValidationError`` of a bad setting, or of two tokens at once.

    Missing credentials are not a configuration error: :func:`missing_credentials` names them.
    """
    return isinstance(exc, ValidationError) and exc.title in _SETTINGS_TITLES
