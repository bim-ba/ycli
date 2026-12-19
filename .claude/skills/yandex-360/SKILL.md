---
name: yandex-360
description: >-
  Use first for any Yandex 360 task — Yandex Tracker, Yandex Wiki, Yandex Forms,
  a Yandex issue key, or the `ycli` command — to set up auth, pick a surface
  (CLI / MCP / SDK), and route to the right domain skill.
metadata:
  category: workflow
---
# Yandex 360 (ycli)

`ycli` talks to Yandex 360 services through one codebase exposed three ways. This skill
gets access configured and routes you to the right domain skill.

## When to use

- Before the first Yandex 360 call in a session — to set up auth and pick a surface.
- To decide **which surface** (CLI / MCP / SDK) fits the task.
- To decide **which domain skill** to load next.

## When NOT to use

- Once access is configured and you know the domain — load the domain skill directly
  (`yandex-360-tracker`, `yandex-360-wiki`, `yandex-360-forms`, `yandex-360-datalens`).

## 1. Install

`ycli` is published on PyPI as **`yandex-cli`** (managed with `uv`):

```bash
uv add yandex-cli           # into a project (CLI + SDK)
uv add 'yandex-cli[mcp]'    # …with the MCP server
# or run ad-hoc:
uvx yandex-cli --help
```

## 2. Authenticate (required before any call)

Both variables must be set in the environment:

```bash
export YANDEX_ID_OAUTH_TOKEN=...        # OAuth token — https://oauth.yandex.ru/
export YANDEX_ID_ORGANIZATION_ID=...    # Yandex 360 organization id (admin panel)
```

A missing or empty variable stops the CLI, and fails an MCP tool call, with a message naming
it and pointing at `ycli auth login`. `ycli auth status` (the `status_get` MCP tool) reports
whose token it is (Yandex ID), the organization (its id, and its name when the token has the
`directory:read_organization` scope) and whether each service accepts the token;
`ycli <service> auth status` probes just one. The SDK clients never read the environment: they
take the values as constructor arguments and raise `ValueError` on an empty one.
Every service takes the org id in one canonical header, `X-Org-Id` (HTTP header names are
case-insensitive per RFC 9110, so casing never matters — even in raw HTTP). The clients set
it for you.

## 3. Pick a surface

| Surface | Use when | How |
|---------|----------|-----|
| **CLI** | Interactive / shell / scripting | `uv run ycli <domain> <group> <cmd>` (e.g. `uv run ycli tracker issues get ISSUE_KEY`) |
| **MCP server** | An LLM agent needs Yandex 360 tools | Run `ycli mcp start` (stdio; needs the `[mcp]` extra); read/write tools namespaced `tracker_*`, `wiki_*`, `forms_*`, plus `status_get` and `schema_get` (`ycli mcp methods` lists them). A tool whose body is too large to list shows it as a free-form object and names its schema: read it with `schema_get`, one definition at a time. The same tool shows what a tool answers before you call it: `schema_get` with `tool`, then `tool` and `name` for a part. `ycli mcp start --read-only` serves the reads-only view; `--toolsets core` (about 40 everyday tools) or `--toolsets tracker,wiki` narrows the set when a host caps tools per request (VS Code: 128) |
| **Python SDK** | Programmatic use inside Python | `from ycli.yandex.tracker.client import TrackerClient` → `TrackerClient(oauth_token=…, organization_id=…)` |

An endpoint no command wraps: `ycli api PATH --service tracker|wiki|forms` (`gh api`-style `-f`/`-F` fields, `--paginate` for Tracker and Wiki; CLI only). A field makes the call a POST: a read with a parameter needs `-X GET`, or the parameter in the path (`pages/7?fields=content`).

Objects as files in git (Wiki pages, Tracker triggers): `ycli sync pull | status | diff | push`, from the root of the repository (`ycli sync --help`). CLI only: it works in your working tree, which an MCP server does not have.

Registering the MCP server with a client (e.g. Claude Code `.mcp.json`):

```json
{
  "mcpServers": {
    "yandex": { "command": "uvx", "args": ["--from", "yandex-cli[mcp]", "ycli", "mcp", "start"] }
  }
}
```

> **Reads vs writes on MCP:** the server is **read/write** with honest annotations.
> Reads carry `readOnlyHint=True`; writes carry `readOnlyHint=False` plus an explicit
> `destructiveHint` (`true` on delete/clear/abort-class tools) and `idempotentHint` on
> PATCH-style edits. Treat `destructiveHint=true` tools with care — prefer confirming
> with the user before calling them. For cautious deployments, `ycli mcp start
> --read-only` hides every write tool. A **download** (an attachment, an export, a key
> set) hands the file over as a file, which a client that takes files from tools (Claude
> Code, Cowork) saves where you can open it.

## 4. Route to a domain skill

| Task is about… | Load |
|----------------|------|
| Issues, epics, comments, transitions, links, worklog, changelog | **`yandex-360-tracker`** |
| Wiki pages, full-text search, page tree, page moves, revisions, backlinks, comments, attachments, page access, YFM authoring | **`yandex-360-wiki`** |
| Forms, questions/schema, responses, publishing | **`yandex-360-forms`** |
| DataLens: signing in and the instance (in progress) | **`yandex-360-datalens`** |

Each domain skill documents its CLI commands, MCP tools, SDK client, and the API quirks
that matter for that service.

## 5. Read Yandex API docs as Markdown

When a question goes beyond what the skills cover (an unwrapped endpoint, a field's exact
semantics, a service ycli does not wrap yet), read the official docs directly, as Markdown:

- **Index first:** each docs site publishes an `llms.txt` page index whose links already
  point at Markdown, e.g. `https://yandex.ru/support/tracker/ru/llms.txt`,
  `https://yandex.ru/support/wiki/ru/llms.txt`, `https://yandex.ru/support/forms/ru/llms.txt`,
  `https://yandex.ru/dev/api360/doc/ru/llms.txt`.
- **Any page as Markdown:** append `.md` to a docs page URL, e.g.
  `https://yandex.ru/support/tracker/ru/api-ref/issues/get-issue.md` returns
  `text/markdown` instead of the HTML page.
- **Machine-readable specs** where Yandex publishes them: Wiki
  `https://api.wiki.yandex.net/v1/openapi.json`, Forms
  `https://api.forms.yandex.net/v1/openapi.json`.

## Guardrails

- **Never hardcode the token or org id** — always read them from the environment.
- **Respect the MCP annotations** — write tools declare `readOnlyHint=False`; anything
  with `destructiveHint=true` deletes data, so confirm intent before calling it. A tool that
  grants access (a role, a permission, an access binding, an embedding) says so in its
  description and is marked so that the client asks a person on every call; where nobody can
  be asked the call is denied, and the CLI with `--yes` is the way, after the user agreed. If the
  session must not write at all, run the server with `ycli mcp start --read-only`.
- **CLI deletes and grants ask first** — a command that deletes data or grants access prompts on a terminal and, without
  one (an agent's shell), exits 2 unless given `--yes`; confirm intent with the user before
  adding it. `--dry-run` prints the write request instead of sending it (a write tool takes
  `dry_run: true` for the same plan), the JSON result pipes
  to `jq`, and the exit code says what failed (3 not found, 4 auth, 5 rate limited,
  6 transient).
- **A long listing comes in pieces** — a list tool returns `{items, truncated, next}`, 50
  items unless you give `limit` (a command gives 500); when
  `truncated` is true, call it again with that `next`, its required arguments as they were
  and nothing else but `limit` (the token carries its listing; an argument that differs from
  it is refused by name). `all=true` returns everything at once and can overflow the context.
  On the CLI the same three are `--limit`, `--all` and `--next`.
- **Downloads hand over files** — an attachment/export/keyset download tool answers the file
  itself (an image as an image). A file bigger than `YCLI__HTTP__MAX_TOOL_FILE_BYTES` comes in
  parts: the first answer says how many, `part` asks for each of the others, and the agent joins
  them in order.
- **One token, three services** — the same OAuth token works for Tracker, Wiki, and Forms
  provided it carries the needed scopes (Forms needs `forms:read` / `forms:write`; MCP
  writes need the write scopes too).
