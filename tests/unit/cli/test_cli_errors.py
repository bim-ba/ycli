"""format_cli_error — the human message (plus next-step hints) for a fatal CLI error."""

import json
import subprocess
import sys

import pytest
import typer
from pydantic import BaseModel, ValidationError
from rich.text import Text
from typer._click.exceptions import ClickException, NoSuchOption, UsageError

from tests.hosts import FORMS_BASE, TRACKER_BASE
from ycli.cli.app import main
from ycli.cli.errors import describe_cli_error, exit_code_for, format_cli_error
from ycli.cli.exit_codes import ExitCode
from ycli.settings import Credentials
from ycli.yandex.errors import (
    YandexAuthError,
    YandexClientError,
    YandexConnectionError,
    YandexInvalidRequestError,
    YandexNotFoundError,
    YandexRateLimitError,
    YandexServerError,
    YandexStaleContinuationError,
    YandexTimeoutError,
    YandexUnexpectedReplyError,
)


def test_auth_error_appends_login_hint():
    message = format_cli_error(YandexAuthError("401 Unauthorized", status=401))
    assert message.startswith("Error: 401 Unauthorized")
    assert "ycli auth login" in message
    assert "YANDEX_ID_OAUTH_TOKEN" in message


def test_permission_error_points_at_access_not_at_signing_in():
    message = format_cli_error(YandexAuthError("403 Forbidden", status=403))
    assert message.startswith("Error: 403 Forbidden")
    assert "lacks access" in message
    assert "auth login" not in message


def test_non_auth_error_has_no_login_hint():
    message = format_cli_error(YandexServerError("503 Unavailable", status=503))
    assert message == "Error: 503 Unavailable"
    assert "auth login" not in message


def _missing_credentials_error(monkeypatch, tmp_path) -> ValidationError:
    """Build the real pydantic error raised when neither credential env var is set."""
    monkeypatch.delenv("YANDEX_ID_OAUTH_TOKEN", raising=False)
    monkeypatch.delenv("YANDEX_ID_ORGANIZATION_ID", raising=False)
    with pytest.raises(ValidationError) as exc_info:
        Credentials()
    return exc_info.value


def test_missing_both_credentials_routes_to_auth_login(monkeypatch, tmp_path):
    message = format_cli_error(_missing_credentials_error(monkeypatch, tmp_path))
    assert "ycli auth login" in message
    assert "YANDEX_ID_OAUTH_TOKEN" in message
    assert "YANDEX_ID_ORGANIZATION_ID" in message
    assert "are not set" in message  # plural form for two missing vars
    assert not message.startswith("Error:")  # a friendly banner, not a raw validation dump


def test_missing_single_credential_uses_singular_phrasing(monkeypatch):
    monkeypatch.setenv("YANDEX_ID_OAUTH_TOKEN", "present")
    monkeypatch.delenv("YANDEX_ID_ORGANIZATION_ID", raising=False)
    with pytest.raises(ValidationError) as exc_info:
        Credentials()
    message = format_cli_error(exc_info.value)
    assert "YANDEX_ID_ORGANIZATION_ID is not set" in message
    assert "YANDEX_ID_OAUTH_TOKEN" not in message  # the one that IS set is not named


def test_a_model_that_does_not_validate_is_printed_field_by_field():
    class _Model(BaseModel):
        count: int

    with pytest.raises(ValidationError) as exc_info:
        _Model(count="not-an-int")  # ty: ignore[invalid-argument-type]
    message = format_cli_error(exc_info.value)
    assert message.startswith(
        "The request cannot be built:\n  count: Input should be a valid integer"
    )
    assert "auth login" not in message


def test_invalid_app_config_names_the_environment_variable(monkeypatch):
    from ycli.settings import AppConfig

    monkeypatch.setenv("YCLI__LOGGING__LEVEL", "bogus")
    monkeypatch.setenv("YCLI__HTTP__RETRIES", "-1")
    with pytest.raises(ValidationError) as caught:
        AppConfig()
    message = format_cli_error(caught.value)
    assert message.startswith("Invalid configuration:")
    assert "YCLI__LOGGING__LEVEL: Input should be" in message
    assert "YCLI__HTTP__RETRIES: Input should be greater than or equal to 0" in message


def test_not_found_hint_says_to_check_the_id_and_visibility():
    message = format_cli_error(YandexNotFoundError("404 Not Found", status=404))
    assert message.startswith("Error: 404 Not Found")
    assert "check the id or key" in message


@pytest.mark.parametrize(
    ("retry_after", "wording"),
    [(30.0, "wait 30 s (Retry-After)"), (1.5, "wait 1.5 s"), (None, "wait a little")],
)
def test_rate_limit_hint_names_retry_after_when_the_server_sent_it(retry_after, wording):
    message = format_cli_error(YandexRateLimitError("429", status=429, retry_after=retry_after))
    assert wording in message


def _invalid_app_config(monkeypatch) -> ValidationError:
    from ycli.settings import AppConfig

    monkeypatch.setenv("YCLI__HTTP__RETRIES", "-1")
    with pytest.raises(ValidationError) as caught:
        AppConfig()
    return caught.value


def test_a_missing_credential_exits_as_an_auth_failure(monkeypatch, tmp_path):
    assert exit_code_for(_missing_credentials_error(monkeypatch, tmp_path)) == ExitCode.AUTH


def test_an_invalid_configuration_exits_as_a_usage_error(monkeypatch):
    assert exit_code_for(_invalid_app_config(monkeypatch)) == ExitCode.USAGE


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (YandexAuthError("401", status=401), ExitCode.AUTH),
        (YandexAuthError("403", status=403), ExitCode.AUTH),
        (YandexNotFoundError("404", status=404), ExitCode.NOT_FOUND),
        (YandexRateLimitError("429", status=429), ExitCode.RATE_LIMITED),
        (YandexServerError("503", status=503), ExitCode.TRANSIENT),
        (YandexTimeoutError("polled too long"), ExitCode.TRANSIENT),
        (YandexConnectionError("no route"), ExitCode.TRANSIENT),
        (YandexClientError("400", status=400), ExitCode.FAILURE),
        (YandexUnexpectedReplyError("the reply does not fit"), ExitCode.FAILURE),
        (YandexInvalidRequestError("pass exactly one of a or b"), ExitCode.USAGE),
        (UsageError("No such option: --bogus"), ExitCode.USAGE),
        (ClickException("cannot open the file"), ExitCode.FAILURE),
        (RuntimeError("anything unmapped"), ExitCode.FAILURE),
    ],
)
def test_every_error_kind_has_its_exit_code(error, code):
    assert exit_code_for(error) == code


def test_a_request_model_that_does_not_validate_is_a_usage_error():
    class _Model(BaseModel):
        count: int

    with pytest.raises(ValidationError) as exc_info:
        _Model(count="not-an-int")  # ty: ignore[invalid-argument-type]
    assert exit_code_for(exc_info.value) == ExitCode.USAGE


def _fail_with(monkeypatch, error: Exception) -> None:
    """Make ``main()`` run a one-command app that raises ``error``, on an empty command line."""
    failing = typer.Typer()

    @failing.command()
    def run() -> None:
        raise error

    monkeypatch.setattr("ycli.cli.app.app", failing)
    monkeypatch.setattr("sys.argv", ["ycli"])


@pytest.mark.parametrize(
    ("error", "code"),
    [(YandexNotFoundError("gone", status=404), 3), (YandexServerError("down", status=502), 6)],
)
def test_main_exits_with_the_code_of_the_failure(monkeypatch, capsys, error, code):
    _fail_with(monkeypatch, error)
    with pytest.raises(SystemExit) as exited:
        main()
    assert exited.value.code == code
    assert json.loads(capsys.readouterr().err)["message"] == str(error)


def test_the_root_help_lists_the_exit_codes():
    from typer.testing import CliRunner

    from ycli.cli.app import app

    help_text = " ".join(CliRunner().invoke(app, ["--help"]).stdout.split())
    assert "Exit codes: 0 ok" in help_text
    assert "6 transient" in help_text


@pytest.mark.parametrize(
    ("selectors", "sent"),
    [
        ([], {}),
        (["--answer-id", "7", "--answer-key", "k"], {"answer_id": "7", "answer_key": "k"}),
        (["--answer-id", "0", "--answer-key", "k"], {"answer_id": "0", "answer_key": "k"}),
    ],
    ids=["neither", "both", "a zero id counts as given"],
)
def test_an_answer_selector_is_sent_as_given(api, monkeypatch, selectors, sent):
    api.add("GET", f"{FORMS_BASE}/answers/integrations", json=[])
    monkeypatch.setattr("sys.argv", ["ycli", "forms", "answers", "integrations-list", *selectors])
    with pytest.raises(SystemExit) as exited:
        main()
    assert exited.value.code == ExitCode.OK
    assert dict(api.calls[0].url.params) == sent


@pytest.mark.parametrize(
    ("argv", "lines"),
    [
        (["forms", "questions", "create", "S", "--label", "x"], ["body: needs `type` to tell"]),
        (
            ["forms", "conditions", "submit", "create", "S"],
            ["operator: is required", "items: is required"],
        ),
        (["tracker", "gaps", "create", "--user", "ann"], ["workflow: is required"]),
    ],
)
def test_a_request_the_arguments_do_not_fill_names_the_missing_fields(
    api, monkeypatch, capsys, argv, lines
):
    """One formatter says what is missing, so no command keeps a check of its own (#286)."""
    monkeypatch.setattr("sys.argv", ["ycli", *argv])
    with pytest.raises(SystemExit) as exited:
        main()
    assert exited.value.code == ExitCode.USAGE
    printed = json.loads(capsys.readouterr().err)["message"]
    assert printed.startswith("The request cannot be built:")
    assert all(line in printed for line in lines)
    assert "pydantic" not in printed
    assert api.calls == []


def test_a_reply_that_does_not_fit_its_model_is_a_failure_not_a_usage_error(
    api, monkeypatch, capsys
):
    """The request went out; what failed is reading the answer, so the exit code is not 2."""
    api.add("GET", f"{TRACKER_BASE}/queues/", json={"not": "a list"})
    monkeypatch.setattr("sys.argv", ["ycli", "tracker", "queues", "list"])
    with pytest.raises(SystemExit) as exited:
        main()
    assert exited.value.code == ExitCode.FAILURE
    printed = capsys.readouterr().err
    assert "the reply to GET queues/ does not fit what ycli expects" in printed
    assert len(api.calls) == 1


@pytest.mark.parametrize(
    ("code", "kind"),
    [
        (ExitCode.OK, "ok"),
        (ExitCode.FAILURE, "failure"),
        (ExitCode.USAGE, "usage"),
        (ExitCode.NOT_FOUND, "not_found"),
        (ExitCode.AUTH, "auth"),
        (ExitCode.RATE_LIMITED, "rate_limited"),
        (ExitCode.TRANSIENT, "transient"),
        (ExitCode.CHANGES, "changes"),
        (ExitCode.DIVERGED, "diverged"),
        (ExitCode.STALE, "stale"),
    ],
)
def test_every_exit_code_has_its_kind(code, kind):
    assert code.kind == kind


@pytest.mark.parametrize(
    ("error", "kind", "hint"),
    [
        (YandexClientError("400 Bad Request", status=400), "failure", None),
        (YandexInvalidRequestError("pass exactly one of a or b"), "usage", None),
        (YandexNotFoundError("404 Not Found", status=404), "not_found", "check the id or key"),
        (YandexAuthError("401 Unauthorized", status=401), "auth", "ycli auth login"),
        (YandexRateLimitError("429", status=429, retry_after=30), "rate_limited", "wait 30 s"),
        (YandexServerError("503 Unavailable", status=503), "transient", None),
        (YandexStaleContinuationError("the token expired"), "stale", None),
    ],
)
def test_a_failure_prints_the_kind_of_its_exit_code(monkeypatch, capsys, error, kind, hint):
    """The default ``auto`` on a pipe is JSON: one object on stderr, nothing on stdout."""
    _fail_with(monkeypatch, error)
    with pytest.raises(SystemExit) as exited:
        main()
    assert exited.value.code == exit_code_for(error)
    captured = capsys.readouterr()
    assert captured.out == ""
    envelope = json.loads(captured.err)
    assert envelope["kind"] == kind == exit_code_for(error).kind
    assert envelope["message"] == str(error)
    if hint is None:
        assert envelope["hint"] is None
    else:
        assert hint in envelope["hint"]


def _not_found(api, monkeypatch, capsys, argv: list[str]) -> tuple[str, str]:
    """Run ``ycli queues list`` against a 404 with ``argv`` around it; stdout and stderr."""
    api.add("GET", f"{TRACKER_BASE}/queues/", json={"errorMessages": ["gone"]}, status=404)
    monkeypatch.setattr("sys.argv", ["ycli", *argv])
    with pytest.raises(SystemExit) as exited:
        main()
    assert exited.value.code == ExitCode.NOT_FOUND
    captured = capsys.readouterr()
    return captured.out, captured.err


@pytest.mark.parametrize("output_format", ["json", "ndjson"])
@pytest.mark.parametrize("before_the_command", [True, False], ids=["root -o", "leaf -o"])
def test_a_json_format_prints_the_failure_as_one_json_object_on_stderr(
    api, monkeypatch, capsys, output_format, before_the_command
):
    command, option = ["tracker", "queues", "list"], ["-o", output_format]
    argv = [*option, *command] if before_the_command else [*command, *option]
    out, err = _not_found(api, monkeypatch, capsys, argv)
    assert out == ""
    assert err.count("\n") == 1
    envelope = json.loads(err)
    assert list(envelope) == ["kind", "message", "hint"]
    assert envelope["kind"] == "not_found"
    assert "404" in envelope["message"]
    assert "check the id or key" in envelope["hint"]


def test_auto_is_json_on_a_pipe_and_text_on_a_terminal(api, monkeypatch, capsys):
    _, piped = _not_found(api, monkeypatch, capsys, ["tracker", "queues", "list"])
    envelope = json.loads(piped)
    monkeypatch.setattr("rich.console.Console.is_terminal", property(lambda _console: True))
    _, attended = _not_found(api, monkeypatch, capsys, ["tracker", "queues", "list"])
    assert attended == f"Error: {envelope['message']}\nHint: {envelope['hint']}\n"


@pytest.mark.parametrize("output_format", ["yaml", "pretty", "csv", "markdown", "name"])
def test_a_text_format_keeps_the_error_and_hint_lines(api, monkeypatch, capsys, output_format):
    _, as_json = _not_found(api, monkeypatch, capsys, ["-o", "json", "tracker", "queues", "list"])
    envelope = json.loads(as_json)
    out, err = _not_found(
        api, monkeypatch, capsys, ["-o", output_format, "tracker", "queues", "list"]
    )
    assert out == ""
    assert err == f"Error: {envelope['message']}\nHint: {envelope['hint']}\n"


@pytest.mark.parametrize("before_the_command", [True, False], ids=["root -o", "leaf -o"])
def test_an_invalid_configuration_under_json_is_a_usage_envelope(
    monkeypatch, capsys, before_the_command
):
    """The root fails before the command reads its ``-o``, so the raw command line tells."""
    monkeypatch.setenv("YCLI__HTTP__RETRIES", "-1")
    command, option = ["tracker", "queues", "list"], ["-o", "json"]
    argv = [*option, *command] if before_the_command else [*command, *option]
    monkeypatch.setattr("sys.argv", ["ycli", *argv])
    with pytest.raises(SystemExit) as exited:
        main()
    assert exited.value.code == ExitCode.USAGE
    envelope = json.loads(capsys.readouterr().err)
    assert envelope["kind"] == "usage"
    assert envelope["message"].startswith("Invalid configuration:\n  YCLI__HTTP__RETRIES:")
    assert envelope["hint"] is None


def test_a_missing_credential_splits_into_a_message_and_a_hint(monkeypatch, tmp_path):
    error = describe_cli_error(_missing_credentials_error(monkeypatch, tmp_path))
    assert error.kind == "auth"
    assert error.message.startswith("Not signed in — ")
    assert error.hint is not None
    assert error.hint.startswith("Run `ycli auth login`")
    assert error.text == f"{error.message}\n\n{error.hint}"


def test_an_invalid_configuration_with_a_text_format_after_the_command_stays_text(
    monkeypatch, capsys
):
    monkeypatch.setenv("YCLI__HTTP__RETRIES", "-1")
    monkeypatch.setattr("sys.argv", ["ycli", "tracker", "queues", "list", "-o", "yaml"])
    with pytest.raises(SystemExit) as exited:
        main()
    assert exited.value.code == ExitCode.USAGE
    assert capsys.readouterr().err.startswith("Invalid configuration:\n  YCLI__HTTP__RETRIES:")


def _run(monkeypatch, capsys, argv: list[str]) -> tuple[int, str, str]:
    """Run ``ycli argv`` through the console entry point: exit code, stdout, stderr."""
    monkeypatch.setattr("sys.argv", ["ycli", *argv])
    with pytest.raises(SystemExit) as exited:
        main()
    captured = capsys.readouterr()
    return int(exited.value.code or 0), captured.out, captured.err


@pytest.mark.parametrize(
    ("argv", "message", "command"),
    [
        (
            ["tracker", "queues", "list", "--bogus"],
            "No such option: --bogus",
            "tracker queues list",
        ),
        (["tracker", "issues", "get"], "Missing argument 'ISSUE_KEY'.", "tracker issues get"),
        (
            ["tracker", "queues", "list", "--limit", "0"],
            "Invalid value for '--limit': 0 is not in the range x>=1.",
            "tracker queues list",
        ),
        (["trakcer"], "No such command 'trakcer'. Did you mean 'tracker'?", ""),
        (
            ["auth", "login", "--dry-run"],
            "Invalid value for --dry-run: auth login signs in and writes .env; there is nothing "
            "to plan.",
            "auth login",
        ),
    ],
    ids=["unknown option", "missing argument", "bad value", "unknown command", "command refuses"],
)
@pytest.mark.parametrize("output_format", ["json", "ndjson"])
@pytest.mark.parametrize("before_the_command", [True, False], ids=["root -o", "leaf -o"])
def test_a_command_line_click_rejects_is_a_usage_envelope_under_json(
    monkeypatch, capsys, argv, message, command, output_format, before_the_command
):
    option = ["-o", output_format]
    code, out, err = _run(
        monkeypatch, capsys, [*option, *argv] if before_the_command else [*argv, *option]
    )
    assert code == ExitCode.USAGE
    assert out == ""
    assert err.count("\n") == 1
    assert json.loads(err) == {
        "kind": "usage",
        "message": message,
        "hint": f"Try '{' '.join(['ycli', command]).strip()} --help' for help.",
    }


def test_a_format_the_command_line_cannot_name_falls_back_to_auto(monkeypatch, capsys):
    code, _, piped = _run(monkeypatch, capsys, ["-o", "xml", "tracker", "queues", "list"])
    assert code == ExitCode.USAGE
    assert json.loads(piped)["message"].startswith("Invalid value for '--format' / '-o': 'xml'")
    monkeypatch.setattr("rich.console.Console.is_terminal", property(lambda _console: True))
    _, _, attended = _run(monkeypatch, capsys, ["-o", "xml", "tracker", "queues", "list"])
    assert Text.from_ansi(attended).plain.startswith("Usage: ycli [OPTIONS] COMMAND [ARGS]...")


@pytest.mark.parametrize("output_format", ["yaml", "pretty", "csv", "markdown", "name"])
def test_a_text_format_leaves_a_command_line_error_to_click(monkeypatch, capsys, output_format):
    argv = ["tracker", "queues", "list", "--bogus", "-o", output_format]
    code, out, err = _run(monkeypatch, capsys, argv)
    assert code == ExitCode.USAGE
    assert out == ""
    assert err.startswith(
        "Usage: ycli tracker queues list [OPTIONS]\n"
        "Try 'ycli tracker queues list --help' for help.\n"
    )
    assert "No such option: --bogus" in err


def test_auto_on_a_terminal_leaves_a_command_line_error_to_click(monkeypatch, capsys):
    monkeypatch.setattr("rich.console.Console.is_terminal", property(lambda _console: True))
    code, _, err = _run(monkeypatch, capsys, ["tracker", "queues", "list", "--bogus"])
    assert code == ExitCode.USAGE
    assert Text.from_ansi(err).plain.startswith("Usage: ycli tracker queues list [OPTIONS]\n")


@pytest.mark.parametrize(
    "argv",
    [
        ["-o", "json", "--help"],
        ["tracker", "queues", "list", "--help", "-o", "json"],
        ["-o", "json", "--version"],
    ],
    ids=["root help", "command help", "version"],
)
def test_help_and_version_still_exit_zero_under_json(monkeypatch, capsys, argv):
    code, out, err = _run(monkeypatch, capsys, argv)
    assert (code, err) == (0, "")
    assert out


def test_a_group_given_no_command_prints_its_help_not_an_error(monkeypatch, capsys):
    code, out, err = _run(monkeypatch, capsys, ["-o", "json", "tracker"])
    assert (code, err) == (ExitCode.USAGE, "")
    assert "Usage: ycli tracker [OPTIONS] COMMAND [ARGS]..." in out


def test_completion_still_completes_a_command_line_click_would_reject(monkeypatch):
    from typer.testing import CliRunner

    from ycli.cli.app import app

    words = "ycli -o json tracker queues list --bogus --li"
    environment = {"_YCLI_COMPLETE": "complete_bash", "COMP_WORDS": words, "COMP_CWORD": "7"}
    result = CliRunner().invoke(app, [], env=environment, prog_name="ycli")
    assert (result.exit_code, result.output) == (0, "--limit\n")


def test_a_commands_own_format_option_is_not_the_output_format(api, monkeypatch, capsys):
    """``forms answers export --format json`` asks for a JSON file, not for JSON on stderr."""
    survey = "686d0a1b2c3d4e5f00000030"
    api.add("POST", f"{FORMS_BASE}/surveys/{survey}/answers/export", json={}, status=404)
    monkeypatch.setattr("rich.console.Console.is_terminal", property(lambda _console: True))
    argv = ["forms", "answers", "export", survey, "--format", "json"]
    code, _, err = _run(monkeypatch, capsys, argv)
    assert code == ExitCode.NOT_FOUND
    assert Text.from_ansi(err).plain.startswith("Error: 404")


def test_a_click_error_without_a_context_has_no_hint():
    error = describe_cli_error(ClickException("cannot open the file"))
    assert (error.kind, error.message, error.hint) == ("failure", "cannot open the file", None)


def _terminal(monkeypatch) -> None:
    """Make stdout a terminal, where ``auto`` prints text."""
    monkeypatch.setattr("rich.console.Console.is_terminal", property(lambda _console: True))


def test_a_format_given_to_one_run_does_not_reach_the_next(monkeypatch, capsys):
    """No run leaves its format behind: a ``-o yaml`` run, then a failure on a pipe is JSON."""
    from typer.testing import CliRunner

    from ycli.cli.app import app

    CliRunner().invoke(app, ["-o", "yaml", "tracker", "queues", "list", "--bogus"])
    _fail_with(monkeypatch, YandexNotFoundError("gone", status=404))
    with pytest.raises(SystemExit):
        main()
    assert json.loads(capsys.readouterr().err)["kind"] == "not_found"


SURVEY = "686d0a1b2c3d4e5f00000030"
REPORT = ["tracker", "entities", "reports-create", "--summary", "S", "--query", "Q"]


@pytest.mark.parametrize(
    ("argv", "as_json"),
    [
        (["-o", "json", "forms", "answers", "export", "--format", "csv"], True),
        (["-o", "yaml", "forms", "answers", "export", "--format", "json"], False),
        (["forms", "answers", "export", "--format", "csv"], True),  # auto on a pipe
        (["-o", "json", *REPORT, "--format", "csv", "--bogus"], True),
        (["-o", "yaml", *REPORT, "--format", "json", "--bogus"], False),
    ],
    ids=["json, own csv", "yaml, own json", "auto, own csv", "report json", "report yaml"],
)
def test_a_commands_own_format_is_not_taken_for_the_output_format(
    monkeypatch, capsys, argv, as_json
):
    """A command line Click rejects: only the global ``-o`` decides how the error prints."""
    code, out, err = _run(monkeypatch, capsys, argv)
    assert (code, out) == (ExitCode.USAGE, "")
    if as_json:
        assert json.loads(err)["kind"] == "usage"
    else:
        assert err.startswith("Usage: ycli ")


@pytest.mark.parametrize(
    ("argv", "as_json"),
    [
        (["-o", "json", "forms", "answers", "export", SURVEY, "--format", "csv"], True),
        (["-o", "yaml", "forms", "answers", "export", SURVEY, "--format", "json"], False),
    ],
    ids=["json, own csv", "yaml, own json"],
)
def test_an_invalid_configuration_ignores_a_commands_own_format(monkeypatch, capsys, argv, as_json):
    monkeypatch.setenv("YCLI__HTTP__RETRIES", "-1")
    code, _, err = _run(monkeypatch, capsys, argv)
    assert code == ExitCode.USAGE
    if as_json:
        assert json.loads(err)["message"].startswith("Invalid configuration:")
    else:
        assert err.startswith("Invalid configuration:\n  YCLI__HTTP__RETRIES:")


def test_a_common_field_refused_by_a_command_with_its_own_is_json_under_json(monkeypatch, capsys):
    """The refusal comes after Click parsed the line; the command's ``--format csv`` stays its."""
    argv = ["-o", "json", "-F", "a=1", *REPORT, "--type", "issueFilterExport", "-F", "key"]
    code, out, err = _run(monkeypatch, capsys, [*argv, "--format", "csv"])
    assert (code, out) == (ExitCode.USAGE, "")
    envelope = json.loads(err)
    assert envelope["kind"] == "usage"
    assert "has a --field of its own" in envelope["message"]


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["-vo", "json", "tracker", "queues", "list"], "json"),
        (["-vojson", "tracker", "queues", "list"], "json"),
        (["tracker", "queues", "list", "--bogus", "-yo", "json"], "json"),
        (["-o", "yaml", "tracker", "queues", "list", "-yo", "json"], "json"),
        (["-vo", "yaml", "tracker", "queues", "list", "--bogus"], "yaml"),
        (["-o", "yaml", "tracker", "issues", "create", "--summary", "-ojson", "--bogus"], "yaml"),
        (["-o", "yaml", "tracker", "issues", "create", "--summary", "--format=json"], "yaml"),
        (["-o", "json", "tracker", "issues", "create", "--summary", "--", "-o", "yaml"], "yaml"),
        (["-o", "yaml", "tracker", "issues", "create", "--", "-o", "json"], "yaml"),
        (["-o", "json", "forms", "answers", "export", "S", "--format", "csv"], "json"),
        (["forms", "answers", "export", "S", "--format", "json"], "auto"),
        (["-o", "xml", "tracker", "queues", "list", "-o", "ndjson"], "ndjson"),
        (["tracker", "queues", "list", "-o", "xml"], "auto"),
        (["--bogus", "tracker", "queues", "list", "-o", "json"], "auto"),
        (["trakcer", "queues", "list", "-o", "json"], "auto"),
        (["-o", "json", "--version", "tracker"], "json"),
        ([], "auto"),
    ],
    ids=[
        "root cluster",
        "root cluster, value attached",
        "leaf cluster after an unknown option",
        "leaf over root",
        "root cluster, text",
        "a value that looks like -o",
        "a value that looks like --format",
        "a value that is --",
        "after --",
        "a command's own --format",
        "a command's own --format alone",
        "a bad root format",
        "a bad leaf format",
        "an unknown root option",
        "an unknown command",
        "version",
        "nothing",
    ],
)
def test_the_format_is_read_by_clicks_parser(argv, expected):
    from typer.main import get_command

    from ycli.cli.app import app, format_of

    assert format_of(get_command(app), argv) == expected


@pytest.mark.parametrize(
    "argv",
    [
        ["-vo", "json", "tracker", "queues", "list", "--bogus"],
        ["tracker", "queues", "list", "--bogus", "-yo", "json"],
    ],
    ids=["root cluster", "leaf cluster"],
)
def test_a_json_format_in_a_flag_cluster_is_json_on_a_terminal(monkeypatch, capsys, argv):
    _terminal(monkeypatch)
    code, _, err = _run(monkeypatch, capsys, argv)
    assert code == ExitCode.USAGE
    assert json.loads(err)["message"] == "No such option: --bogus"


def test_an_unmapped_error_is_a_failure_envelope_under_json(api, monkeypatch, capsys, tmp_path):
    """``-O`` into a folder that is not there: a traceback in text, the envelope under JSON."""
    api.add("GET", f"{TRACKER_BASE}/issues/JUNE-2/attachments/4159/a.txt", content=b"bytes")
    argv = ["tracker", "attachments", "download", "JUNE-2", "4159", "a.txt"]
    target = ["-O", str(tmp_path / "missing" / "a.txt")]
    code, out, err = _run(monkeypatch, capsys, ["-o", "json", *argv, *target])
    assert (code, out) == (ExitCode.FAILURE, "")
    envelope = json.loads(err)
    assert envelope["kind"] == "failure"
    assert "No such file or directory" in envelope["message"]
    monkeypatch.setattr("sys.argv", ["ycli", "-o", "yaml", *argv, *target])
    with pytest.raises(FileNotFoundError):
        main()


def test_an_unmapped_error_without_text_is_named_by_its_type(monkeypatch, capsys):
    """A bare ``RuntimeError()`` on a pipe still says what failed."""
    _fail_with(monkeypatch, RuntimeError())
    with pytest.raises(SystemExit) as exited:
        main()
    assert exited.value.code == ExitCode.FAILURE
    assert json.loads(capsys.readouterr().err)["message"] == "RuntimeError"


def test_a_root_command_reused_after_a_standalone_run_raises_as_click_does():
    """A standalone run leaves no JSON printing behind for a later library call."""
    from ycli.cli.app import app

    command = typer.main.get_command(app)
    with pytest.raises(SystemExit):
        command.main(["-o", "json", "--help"], prog_name="ycli")
    with pytest.raises(NoSuchOption):
        command.make_context("ycli", ["-o", "json", "--bogus"])


def test_an_unmapped_error_keeps_its_traceback_on_a_terminal(monkeypatch):
    _fail_with(monkeypatch, RuntimeError("a bug"))
    _terminal(monkeypatch)
    with pytest.raises(RuntimeError, match="a bug"):
        main()


def test_a_run_that_is_not_standalone_raises_as_click_does(capsys):
    """``standalone_mode=False`` hands every failure to the caller and prints nothing."""
    from typer._click.exceptions import NoSuchOption
    from typer.main import get_command

    from ycli.cli.app import app

    argv = ["-o", "json", "tracker", "queues", "list", "--bogus"]
    with pytest.raises(NoSuchOption):
        get_command(app).main(argv, prog_name="ycli", standalone_mode=False)
    assert capsys.readouterr() == ("", "")


def test_version_through_the_entry_point_loads_no_output_layer():
    """A failure imports what prints it; ``--version`` never fails, so it pays for none of it."""
    script = (
        "import sys\n"
        "sys.argv = ['ycli', '--version']\n"
        "from ycli.cli.app import main\n"
        "try:\n"
        "    main()\n"
        "except SystemExit:\n"
        "    pass\n"
        "print(' '.join(m for m in ('ycli.cli.output', 'yaml', 'rich') if m in sys.modules))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True
    )
    assert result.stdout.split("\n")[-2] == ""


def test_a_command_without_a_help_option_gets_no_help_hint():
    from typer.core import TyperCommand

    command = TyperCommand("bare", add_help_option=False)
    error = UsageError("missing", ctx=typer.Context(command))
    assert describe_cli_error(error).hint is None


def test_a_click_error_with_a_code_ycli_does_not_name_is_a_failure():
    error = ClickException("odd")
    error.exit_code = 42
    assert exit_code_for(error) == ExitCode.FAILURE
