"""format_cli_error — the human message (plus next-step hints) for a fatal CLI error."""

import json

import pytest
from pydantic import BaseModel, ValidationError
from rich.text import Text
from typer._click.exceptions import ClickException, UsageError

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


@pytest.mark.parametrize(
    ("error", "code"),
    [(YandexNotFoundError("gone", status=404), 3), (YandexServerError("down", status=502), 6)],
)
def test_main_exits_with_the_code_of_the_failure(monkeypatch, capsys, error, code):
    def failing_app() -> None:
        raise error

    monkeypatch.setattr("ycli.cli.app.app", failing_app)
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

    def failing_app() -> None:
        raise error

    monkeypatch.setattr("ycli.cli.app.app", failing_app)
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
