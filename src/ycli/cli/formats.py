"""``OutputFormat`` — the global ``--format`` choices (kept apart so the CLI root stays light)."""

import enum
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


# The format a failed command was given, kept as the error leaves the Click context that held it.
failed_format: ContextVar[OutputFormat] = ContextVar("failed_format")
