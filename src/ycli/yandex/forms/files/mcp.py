"""Forms files FastMCP tools: verify and download reads, delete write (honest hints).

``download`` hands the stored file over as a file (an image as an image). ``upload`` takes a
local file's raw bytes as multipart, so it stays CLI/SDK-only; ``verify`` is a read done via
POST.
"""

from typing import Annotated

from fastmcp.dependencies import Depends
from pydantic import Field

from ycli.settings import AppConfig
from ycli.yandex.forms.client import FormsClient
from ycli.yandex.forms.dependencies import (
    DESTRUCTIVE,
    RO,
    FileResult,
    Part,
    app_config,
    file_result,
    for_part,
    forms_client,
    new_server,
)
from ycli.yandex.forms.files.models import FileIn
from ycli.yandex.forms.models import FileOut
from ycli.yandex.models import Ack, ItemList

mcp = new_server("forms-files")


@mcp.tool(name="files_verify", annotations={**RO, "title": "Verify Forms files"})
def verify(
    survey_id: Annotated[str, Field(description="Form id (24-char hex) the files belong to.")],
    files: Annotated[
        list[FileIn],
        Field(description="File references to check — each a ``{path, url}`` from an upload."),
    ],
    client: FormsClient = Depends(forms_client),
) -> ItemList[FileOut]:
    """Check the upload/scan status and download access of already-uploaded form-filling files.

    A read done via POST — nothing is mutated. Each returned item's ``check_status`` is one of
    ``check``, ``ready``, ``infected``, ``error``, ``deleted``. ``files_download`` hands a file
    itself over; uploading one is CLI/SDK-only.
    """
    return client.files.verify(survey_id, files)


@mcp.tool(name="files_download", annotations={**RO, "title": "Download Forms file"})
def download(
    path: Annotated[str, Field(description="File download path (from the upload response).")],
    download: Annotated[
        bool | None, Field(description="Ask the API for a ``Content-Disposition`` filename.")
    ] = None,
    file_hash: Annotated[
        str | None,
        Field(description="Access hash from the upload response, for an anonymous download."),
    ] = None,
    part: Part = None,
    client: FormsClient = Depends(forms_client),
    config: AppConfig = Depends(app_config),
) -> FileResult:
    """A file stored with a form's answers, handed over as a file (an image as an image).

    A client that takes files from tools saves it where you can open it (Claude Code and Cowork do);
    a line before it names the file, its type and size. A file bigger than one answer carries
    (``YCLI__HTTP__MAX_TOOL_FILE_BYTES``) comes in parts: the answer to part 1 says how many,
    ``part`` asks for each of the others, and you join them in order.
    """
    limit = config.http.max_tool_file_bytes
    data = for_part(client, part, limit).files.download(
        path, download=download, file_hash=file_hash
    )
    return file_result(data, limit=limit, part=part)


@mcp.tool(name="files_delete", annotations={**DESTRUCTIVE, "title": "Delete Forms file"})
def delete(
    path: Annotated[
        str | None, Field(description="File download path (from the upload response).")
    ] = None,
    url: Annotated[str | None, Field(description="File download URL.")] = None,
    client: FormsClient = Depends(forms_client),
) -> Ack:
    """Delete a stored form-filling file, identified by its ``path`` and/or ``url``.

    At least one of ``path`` / ``url`` must identify the file. The API answers ``200 OK`` with
    no useful body, so the returned record confirms the accepted action.
    """
    return client.files.delete(path=path, url=url)
