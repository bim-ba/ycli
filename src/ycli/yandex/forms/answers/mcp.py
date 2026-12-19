"""Forms answers FastMCP tools (reads + writes, honest hints).

``export`` starts the async export job, the generic ``operations_get`` tool polls the operation
it returns, and ``export_download`` hands the finished file over as a file. The CLI's
``forms answers export --wait`` does all three in one command.
"""

from typing import Annotated

from fastmcp.dependencies import Depends
from pydantic import Field

from ycli.settings import AppConfig
from ycli.yandex.forms.answers.models import (
    Answer,
    AnswerDetails,
    AnswerExport,
    AnswerFormat,
    AnswerIntegration,
    Column,
)
from ycli.yandex.forms.client import FormsClient
from ycli.yandex.forms.dependencies import (
    DESTRUCTIVE,
    LIMIT_CAP,
    RO,
    WRITE,
    All,
    FileResult,
    Next,
    Part,
    SurveyID,
    app_config,
    file_result,
    for_part,
    forms_client,
    new_server,
)
from ycli.yandex.forms.models import OperationResult
from ycli.yandex.models import Ack, ItemList, Listed, SortDirection

mcp = new_server("forms-answers")


@mcp.tool(name="answers_get", annotations={**RO, "title": "Get Forms answer"})
def get(
    answer_id: Annotated[
        int | None,
        Field(description="Numeric answer id (from ``answers_list``; needs form-edit access)."),
    ] = None,
    answer_key: Annotated[
        str | None,
        Field(description="Answer key hash — works without form-edit access."),
    ] = None,
    client: FormsClient = Depends(forms_client),
) -> AnswerDetails:
    """One full form response by ``answer_id`` or ``answer_key`` (the API takes one of them).

    A flat query-param route (``GET /v1/answers``) — no survey id needed. Each ``data``
    item is a self-describing question record (``{id, label, type, value, …}``).
    """
    return client.answers.get(answer_id=answer_id, answer_key=answer_key)


@mcp.tool(name="answers_list", annotations={**RO, "title": "List Forms answers"})
def list_(
    survey_id: SurveyID,
    limit: Annotated[
        int | None, Field(ge=1, description=f"Max answers to return; {LIMIT_CAP}")
    ] = None,
    questions: Annotated[
        str | None, Field(description="Comma-separated question ids to return answers for.")
    ] = None,
    use_slugs: Annotated[
        bool | None, Field(description="Name questions and options by slug instead of id.")
    ] = None,
    date_from: Annotated[
        str | None, Field(description="ISO-8601: answers given at or after.")
    ] = None,
    date_to: Annotated[
        str | None, Field(description="ISO-8601: answers given at or before.")
    ] = None,
    ordering: Annotated[
        SortDirection | None,
        Field(description="``asc`` is oldest first; the default is ``desc``."),
    ] = None,
    page_size: Annotated[
        int | None, Field(description="Answers per request (the API's default is 25).")
    ] = None,
    answer_format: Annotated[
        AnswerFormat | None,
        Field(
            description="``default`` (cells aligned to ``columns``) or ``raw`` (each answer's "
            "data as stored, with no ``columns``)."
        ),
    ] = None,
    all: All = False,
    next: Next = None,
    client: FormsClient = Depends(forms_client),
    config: AppConfig = Depends(app_config),
) -> Listed[Answer]:
    """A form's responses, across pages, at most ``limit``.

    The cells of a response (``data``) stand in the order of ``answers_columns_list``, asked
    with the same ``questions`` and ``use_slugs``; ``answer_format="raw"`` gives the data
    keyed by question instead.
    """
    cap = config.http.tool_cap(limit, all_=all)
    return client.answers.list(
        survey_id,
        limit=cap,
        next=next,
        questions=questions,
        use_slugs=use_slugs,
        date_from=date_from,
        date_to=date_to,
        ordering=ordering,
        page_size=page_size,
        answer_format=answer_format,
    ).collect()


@mcp.tool(name="answers_columns_list", annotations={**RO, "title": "List Forms answer columns"})
def columns_list(
    survey_id: SurveyID,
    questions: Annotated[
        str | None, Field(description="Comma-separated question ids to return columns for.")
    ] = None,
    use_slugs: Annotated[
        bool | None, Field(description="Name questions by slug instead of id.")
    ] = None,
    client: FormsClient = Depends(forms_client),
) -> ItemList[Column]:
    """The columns the cells of a response stand in; one response is read to learn them."""
    return client.answers.columns_list(survey_id, questions=questions, use_slugs=use_slugs)


@mcp.tool(name="answers_export", annotations={**WRITE, "title": "Export Forms answers"})
def export(
    survey_id: SurveyID,
    body: AnswerExport,
    client: FormsClient = Depends(forms_client),
) -> OperationResult:
    """Start an async export of a form's answers (csv/xlsx); returns the operation to poll.

    An empty ``body`` exports every answer as ``xlsx``. Poll the returned ``id`` with
    ``operations_get`` until the status is terminal; ``answers_export_download`` then hands the
    finished file over.
    """
    return client.answers.export(survey_id, body)


@mcp.tool(
    name="answers_export_download",
    annotations={**RO, "title": "Download Forms answers export"},
)
def export_download(
    survey_id: SurveyID,
    task_id: Annotated[
        str, Field(description="Id of the export operation, as ``answers_export`` returned it.")
    ],
    part: Part = None,
    client: FormsClient = Depends(forms_client),
    config: AppConfig = Depends(app_config),
) -> FileResult:
    """The file of a finished answers export (csv/xlsx), handed over as a file.

    Start it with ``answers_export`` and poll its ``id`` with ``operations_get`` until the status is
    terminal. A client that takes files from tools saves it where you can open it (Claude Code and
    Cowork do). A file bigger than one answer carries (``YCLI__HTTP__MAX_TOOL_FILE_BYTES``) comes in
    parts: the answer to part 1 says how many, ``part`` asks for each of the others, and you join
    them in order.
    """
    limit = config.http.max_tool_file_bytes
    data = for_part(client, part, limit).answers.export_download(survey_id, task_id)
    return file_result(data, limit=limit, part=part)


@mcp.tool(
    name="answers_integrations_list",
    annotations={**RO, "title": "List Forms answer integrations"},
)
def integrations_list(
    answer_id: Annotated[
        int | None,
        Field(description="Numeric answer id (from ``answers_list``; needs form-edit access)."),
    ] = None,
    answer_key: Annotated[
        str | None,
        Field(description="Answer key hash — works without form-edit access."),
    ] = None,
    client: FormsClient = Depends(forms_client),
) -> ItemList[AnswerIntegration]:
    """The integration runs one answer triggered, by ``answer_id`` or ``answer_key`` (one of them).

    Each entry has the run's ``status`` and the field of its ``type`` (``issue_key``, ``link``,
    ``to_address``, ``url``, ...); ``notifications_get`` has the full run.
    """
    return client.answers.integrations_list(answer_id=answer_id, answer_key=answer_key)


@mcp.tool(
    name="answers_delete",
    annotations={**DESTRUCTIVE, "title": "Delete a Forms answer"},
)
def delete(
    survey_id: Annotated[str, Field(description="Form id (24-char hex).")],
    answer_id: Annotated[int, Field(description="Answer id (integer) from answers_list.")],
    client: FormsClient = Depends(forms_client),
) -> Ack:
    """Delete one answer of a form; ``answers_restore`` brings it back."""
    client.answers.delete(survey_id, answer_id)
    return Ack.deleted("answer", answer_id, from_=f"survey {survey_id}")


@mcp.tool(
    name="answers_restore",
    annotations={**WRITE, "title": "Restore a deleted Forms answer"},
)
def restore(
    survey_id: Annotated[str, Field(description="Form id (24-char hex).")],
    answer_id: Annotated[int, Field(description="Id of the deleted answer (integer).")],
    client: FormsClient = Depends(forms_client),
) -> Ack:
    """Bring a deleted answer of a form back."""
    client.answers.restore(survey_id, answer_id)
    return Ack.restored("answer", answer_id, in_=f"survey {survey_id}")
