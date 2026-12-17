"""``ycli`` root CLI — mounts each domain's sub-app. Domain logic lives in <domain>/cli.py.

Run a subcommand directly: ``uv run ycli wiki pages get <slug>`` (or ``python -m ycli.cli``).
"""

import logging
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import typer
from typer.core import TyperGroup

from ycli.cli.exit_codes import exit_codes_summary
from ycli.cli.formats import OutputFormat
from ycli.cli.lazy import RootGroup, SubApp
from ycli.cli.typedefs import (
    BodyFileOption,
    DryRunOption,
    FieldOption,
    FormatOption,
    ProfileOption,
    YesOption,
)
from ycli.yandex.registry import SERVICES, about, start_command

if TYPE_CHECKING:
    # Typer vendors Click and exposes no public alias for these types.
    from typer import _click

# Where the root context keeps the command line it was given, for a failure to read again.
_ARGUMENTS = "ycli.arguments"


class _Ycli(RootGroup):
    """The root group: every service, then the tooling sub-apps, each imported on first use."""

    sub_apps = (
        *(SubApp(service.name, service.help, service.cli) for service in SERVICES),
        SubApp("auth", "Inspect and obtain Yandex 360 credentials.", "ycli.yandex.status.cli:app"),
        SubApp("mcp", "MCP server control (reads + writes).", "ycli.mcp.cli:app"),
        SubApp("sync", "Yandex 360 content as files in git.", "ycli.cli.sync:app"),
        SubApp(
            "doctor",
            "Check what a working call needs and say what to fix.",
            "ycli.yandex.status.cli:doctor_app",
            command=True,
        ),
        SubApp(
            "api",
            "Call any API endpoint ycli has not wrapped, like `gh api`.",
            "ycli.cli.api:app",
            command=True,
        ),
    )

    # Click prints a failure only in a standalone run; otherwise the caller gets the exception.
    _prints_failures = False

    def main(
        self,
        args: Sequence[str] | None = None,
        prog_name: str | None = None,
        complete_var: str | None = None,
        standalone_mode: bool = True,
        windows_expand_args: bool = True,
        **extra: Any,
    ) -> Any:
        """Run the CLI; only a standalone run prints a failure the JSON way."""
        self._prints_failures = standalone_mode
        try:
            return super().main(
                args, prog_name, complete_var, standalone_mode, windows_expand_args, **extra
            )
        finally:
            self._prints_failures = False

    def make_context(
        self,
        info_name: str | None,
        args: list[str],
        parent: "_click.Context | None" = None,
        **extra: Any,
    ) -> "_click.Context":
        """Parse the root options, keeping the command line for a failure to read again."""
        arguments = tuple(args)  # Click's parser consumes ``args`` in place
        with self._failures_as_json(arguments, resilient=bool(extra.get("resilient_parsing"))):
            context = super().make_context(info_name, args, parent=parent, **extra)
        context.meta[_ARGUMENTS] = arguments
        return context

    def invoke(self, ctx: "_click.Context") -> Any:
        """Run the command; under a JSON format a failure Click would print is JSON too."""
        with self._failures_as_json(ctx.meta.get(_ARGUMENTS, ()), resilient=ctx.resilient_parsing):
            return super().invoke(ctx)

    @contextmanager
    def _failures_as_json(self, arguments: Sequence[str], *, resilient: bool) -> Iterator[None]:
        """Print a Click error or an abort as the JSON object under a JSON format.

        Otherwise Click prints it as before. Completion parses resiliently and prints nothing;
        a bare group's help is not a failure.
        """
        # Typer exports no Click error base; a typer bump that moves it fails the CLI tests.
        from typer._click.exceptions import ClickException, NoArgsIsHelpError

        try:
            yield
        except (ClickException, typer.Abort) as exc:
            if resilient or not self._prints_failures or isinstance(exc, NoArgsIsHelpError):
                raise
            from ycli.cli.errors import describe_cli_error
            from ycli.cli.output import prints_json, render_error

            output_format = format_of(self, arguments)
            if not prints_json(output_format):
                raise
            render_error(describe_cli_error(exc), output_format)
            raise typer.Exit(exc.exit_code if isinstance(exc, ClickException) else 1) from exc


def format_of(command: "_click.Command", arguments: Sequence[str]) -> OutputFormat:
    """The ``--format`` a command line gives, read by Click's own parser as a run reads it.

    The line is parsed again without running anything and without failing: an unknown option
    is skipped and a value that does not convert reads as unset, so a line Click rejects still
    gives what it can. The root's ``-o`` counts, then the command's global one; a command's own
    ``--format`` (``forms answers export``) is not the output format.

    Args:
        command: The root command.
        arguments: The command line after the program name.

    Returns:
        The format the line names, ``auto`` if it names none.

    Examples:
        >>> root = typer.main.get_command(app)
        >>> format_of(root, ["-vojson", "tracker", "queues", "list", "--bogus"])
        <OutputFormat.json: 'json'>
        >>> format_of(root, ["forms", "answers", "export", "S", "--format", "json"])
        <OutputFormat.auto: 'auto'>
    """
    from ycli.cli.global_options import leaf_name

    def parsed(command: "_click.Command", name: str | None, words: list[str], parent: Any) -> Any:
        return command.make_context(
            name, words, parent=parent, resilient_parsing=True, ignore_unknown_options=True
        )

    context = parsed(command, None, [*arguments], None)
    found = context.params.get("output_format")
    # A group's words after its own options; Click names the first of them only privately.
    while isinstance(context.command, TyperGroup) and (
        words := [*context._protected_args, *context.args]
    ):
        name, sub_command, rest = context.command.resolve_command(context, words)
        if sub_command is None:
            break
        context = parsed(sub_command, name, rest, context)
        found = context.params.get(leaf_name("output_format")) or found
    return OutputFormat(found or OutputFormat.auto)


def _render(
    result: object,
    output_format: OutputFormat | None,
    yes: bool,
    dry_run: bool,
    profile: str | None,
    field: list[str] | None,
    body_file: Path | None,
    verbose: int,
    version: bool,
) -> None:
    """Print whatever the command returned; Click passes the root options alongside it."""
    from ycli.cli.output import render

    render(result, output_format or OutputFormat.auto)


def _header() -> str:
    """What `ycli --help` says first: each service in the words the MCP server says of it."""
    services = "\n\n".join(
        f"{service.name} — {about(service)}; start with `{start_command(service)}`."
        for service in SERVICES
    )
    return f"ycli — Yandex 360 API SDK CLI.\n\n{services}"


app = typer.Typer(
    cls=_Ycli,
    name="ycli",
    help=_header(),
    epilog=f"Exit codes: {exit_codes_summary()} (see the README).",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
    rich_markup_mode="rich",
    result_callback=_render,
)


def _version_callback(context: typer.Context, value: bool) -> None:
    """Eager ``--version``: print the installed version and exit before any command runs."""
    if value and not context.resilient_parsing:  # a line read again only to find its format
        from ycli import __version__

        # violation(arch-4): eager, it runs before any command, so there is no result to return;
        # through output.render `--version` would import yaml, rich and pydantic first
        typer.echo(__version__)
        raise typer.Exit


@app.callback()
def _main(
    ctx: typer.Context,
    output_format: FormatOption = OutputFormat.auto,
    yes: YesOption = False,
    dry_run: DryRunOption = False,
    profile: ProfileOption = None,
    field: FieldOption = None,
    body_file: BodyFileOption = None,
    verbose: Annotated[
        int,
        typer.Option(
            "--verbose",
            "-v",
            count=True,
            help="Log to stderr: -v shows HTTP requests, -vv adds debug detail.",
        ),
    ] = 0,
    version: Annotated[  # consumed by the eager _version_callback, not this body
        bool,
        typer.Option(
            "--version",
            callback=_version_callback,
            is_eager=True,
            help="Show the installed ycli version and exit.",
        ),
    ] = False,
) -> None:
    """Declare the global options, configure logging, build the AppContext."""
    from ycli.cli.context import AppContext
    from ycli.log import LogLevel, configure
    from ycli.settings import AppConfig

    # A caller (a test, an embedding app) may hand in its own context; otherwise build one.
    if ctx.obj is None:
        ctx.obj = AppContext(config=AppConfig())
    # Shared, not copied: a leaf's own ``--yes`` lands in this mapping after this body has run.
    ctx.obj.options = ctx.params
    logging_config = ctx.obj.config.logging
    level = logging_config.level
    if verbose:  # -v only ever makes the configured level more verbose
        level = min(
            level,
            LogLevel.INFO if verbose == 1 else LogLevel.DEBUG,
            key=logging.getLevelNamesMapping().__getitem__,
        )
    configure(level=level, log_format=logging_config.format)


def main() -> None:
    """Console-script entry point (``ycli`` / ``yandex-cli``): a failure exits by its kind.

    Under a JSON format an error ycli does not map is the envelope too, with exit 1; in a text
    format its traceback stays, for a report.
    """
    try:
        app()
    except Exception as exc:  # imports wait for a failure: ``--version`` stays light
        from pydantic import ValidationError

        from ycli.cli.errors import describe_cli_error, exit_code_for
        from ycli.cli.output import prints_json, render_error
        from ycli.settings import ProfileError
        from ycli.yandex.errors import YandexError

        output_format = format_of(typer.main.get_command(app), sys.argv[1:])
        mapped = isinstance(exc, YandexError | ValidationError | ProfileError)
        if not mapped and not prints_json(output_format):
            raise
        render_error(describe_cli_error(exc), output_format)
        raise SystemExit(exit_code_for(exc)) from exc
