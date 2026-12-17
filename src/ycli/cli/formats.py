"""``OutputFormat`` — the global ``--format`` choices (kept apart so the CLI root stays light)."""

import enum
from collections.abc import Sequence
from contextvars import ContextVar


class OutputFormat(enum.StrEnum):
    """CLI ``--format`` choices."""

    auto = "auto"
    json = "json"
    yaml = "yaml"
    pretty = "pretty"
    csv = "csv"
    markdown = "markdown"
    ndjson = "ndjson"
    name = "name"


# The format of this invocation as far as the command line has been read, for a failure to use.
given_format: ContextVar[OutputFormat] = ContextVar("given_format")


def format_in(arguments: Sequence[str]) -> OutputFormat:
    """The format raw arguments name before Click reads them: the last ``-o`` that names one.

    Args:
        arguments: The command line after the program name.

    Returns:
        The format the last ``-o`` / ``--format`` given a format names, ``auto`` if none does.

    Examples:
        >>> format_in(["-oyaml", "tracker", "queues", "list", "--format=json"])
        <OutputFormat.json: 'json'>
        >>> format_in(["-o", "yaml", "tracker", "queues", "list", "-o", "xml"])
        <OutputFormat.yaml: 'yaml'>
        >>> format_in(["api", "--", "-o", "json"])
        <OutputFormat.auto: 'auto'>
    """
    found = OutputFormat.auto
    tokens = iter(arguments)
    for token in tokens:
        if token == "--":  # what follows is arguments, not options
            break
        if token in {"-o", "--format"}:
            value = next(tokens, "")
        elif token.startswith("--format="):
            value = token.removeprefix("--format=")
        elif token.startswith("-o"):
            value = token.removeprefix("-o")
        else:
            continue
        if value in OutputFormat:
            found = OutputFormat(value)
    return found
