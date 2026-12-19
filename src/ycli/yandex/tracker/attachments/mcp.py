"""Tracker issue-attachments FastMCP tools: list, get, download, delete and base64 uploads.

A download hands the file over as a file (an image as an image), which a client that takes files
from tools saves where the agent opens it. An upload takes a small file as base64.
"""

from typing import Annotated

from fastmcp.dependencies import Depends
from pydantic import Base64Bytes, Field

from ycli.settings import AppConfig
from ycli.yandex.models import Ack, ItemList
from ycli.yandex.tracker.attachments.models import Attachment
from ycli.yandex.tracker.client import TrackerClient
from ycli.yandex.tracker.dependencies import (
    DESTRUCTIVE,
    RO,
    WRITE,
    FileResult,
    IssueKey,
    Part,
    app_config,
    file_result,
    for_part,
    new_server,
    tracker_client,
)

mcp = new_server("tracker-attachments")


@mcp.tool(
    name="attachments_list",
    annotations={**RO, "title": "List Tracker issue attachments"},
)
def list_(
    issue_key: Annotated[str, Field(description="Issue key or id, e.g. ``JUNE-2``.")],
    client: TrackerClient = Depends(tracker_client),
) -> ItemList[Attachment]:
    """Files attached to a Tracker issue — name, size, MIME type, uploader, download URLs.

    Returns metadata only (an ``ItemList[Attachment]``); use it to discover a file's id and name,
    which ``attachments_download`` takes to hand the file itself over.
    """
    return client.attachments.list(issue_key)


@mcp.tool(
    name="attachments_get",
    annotations={**RO, "title": "Get Tracker attachment metadata"},
)
def get(
    issue_key: Annotated[str, Field(description="Issue key or id, e.g. ``JUNE-2``.")],
    file_id: Annotated[str, Field(description="Attachment file id, from ``attachments_list``.")],
    client: TrackerClient = Depends(tracker_client),
) -> Attachment:
    """One attachment's metadata (name, size, MIME type, uploader, download URL).

    ``attachments_download`` hands the file itself over.
    """
    return client.attachments.get(issue_key, file_id)


@mcp.tool(
    name="attachments_download",
    annotations={**RO, "title": "Download Tracker issue attachment"},
)
def download(
    issue_key: Annotated[str, Field(description="Issue key or id, e.g. ``JUNE-2``.")],
    file_id: Annotated[str, Field(description="Attachment file id, from ``attachments_list``.")],
    filename: Annotated[str, Field(description="Attachment file name, from ``attachments_list``.")],
    part: Part = None,
    client: TrackerClient = Depends(tracker_client),
    config: AppConfig = Depends(app_config),
) -> FileResult:
    """An attachment of a Tracker issue, handed over as a file (an image as an image).

    A client that takes files from tools saves it where you can open it (Claude Code and Cowork do);
    a line before it names the file, its type and size. A file bigger than one answer carries
    (``YCLI__HTTP__MAX_TOOL_FILE_BYTES``) comes in parts: the answer to part 1 says how many,
    ``part`` asks for each of the others, and you join them in order.
    """
    limit = config.http.max_tool_file_bytes
    data = for_part(client, part, limit).attachments.download(issue_key, file_id, filename)
    return file_result(data, limit=limit, name=filename, part=part)


@mcp.tool(
    name="attachments_thumbnails_download",
    annotations={**RO, "title": "Download Tracker attachment thumbnail"},
)
def thumbnails_download(
    issue_key: Annotated[str, Field(description="Issue key or id, e.g. ``JUNE-2``.")],
    file_id: Annotated[str, Field(description="Attachment file id, from ``attachments_list``.")],
    part: Part = None,
    client: TrackerClient = Depends(tracker_client),
    config: AppConfig = Depends(app_config),
) -> FileResult:
    """The preview thumbnail of an image attached to a Tracker issue, as an image to look at.

    Only a graphic file has a thumbnail; ``attachments_download`` hands over the file itself.
    """
    limit = config.http.max_tool_file_bytes
    data = for_part(client, part, limit).attachments.thumbnails_download(issue_key, file_id)
    return file_result(data, limit=limit, part=part)


@mcp.tool(
    name="attachments_delete",
    annotations={**DESTRUCTIVE, "title": "Delete Tracker issue attachment"},
)
def delete(
    issue_key: Annotated[str, Field(description="Issue key or id, e.g. ``JUNE-2``.")],
    file_id: Annotated[str, Field(description="Attachment file id, from ``attachments_list``.")],
    client: TrackerClient = Depends(tracker_client),
) -> Ack:
    """Permanently delete one attachment from a Tracker issue (irreversible).

    Get ``file_id`` from ``attachments_list``. Returns an acknowledgement on success.
    """
    client.attachments.delete(issue_key, file_id)
    return Ack.deleted("attachment", file_id, on=issue_key)


@mcp.tool(
    name="attachments_upload",
    annotations={**WRITE, "title": "Attach file to Tracker issue"},
)
def upload(
    issue_key: Annotated[str, Field(description="Issue key or id, e.g. ``JUNE-2``.")],
    filename: Annotated[str, Field(description="Name of the file being uploaded.")],
    data: Annotated[Base64Bytes, Field(description="The file's bytes, base64-encoded.")],
    rename_to: Annotated[
        str | None, Field(description="Store the file under this name instead of ``filename``.")
    ] = None,
    client: TrackerClient = Depends(tracker_client),
) -> Attachment:
    """Attach a small file to a Tracker issue; returns the created attachment.

    The file travels as base64 in the request, so keep it small; for a large file run
    ``ycli tracker attachments upload`` instead.
    """
    return client.attachments.upload(issue_key, filename=filename, data=data, rename_to=rename_to)


@mcp.tool(
    name="attachments_upload_temp",
    annotations={**WRITE, "title": "Upload temporary Tracker file"},
)
def upload_temp(
    filename: Annotated[str, Field(description="Name of the file being uploaded.")],
    data: Annotated[Base64Bytes, Field(description="The file's bytes, base64-encoded.")],
    rename_to: Annotated[
        str | None, Field(description="Store the file under this name instead of ``filename``.")
    ] = None,
    client: TrackerClient = Depends(tracker_client),
) -> Attachment:
    """Upload a small temporary file to attach when creating an issue or a comment.

    The returned ``id`` goes into ``attachmentIds`` of the issue or comment body, and works
    once. The file travels as base64 in the request, so keep it small.
    """
    return client.attachments.upload_temp(filename=filename, data=data, rename_to=rename_to)


@mcp.tool(
    name="attachments_import",
    annotations={**WRITE, "title": "Import Tracker issue attachment"},
)
def import_(
    issue_key: IssueKey,
    filename: Annotated[str, Field(description="Name the imported file gets on the issue.")],
    created_at: Annotated[
        str, Field(description="Original creation time, ``YYYY-MM-DDThh:mm:ss.sss±hhmm``.")
    ],
    created_by: Annotated[
        str, Field(description="Login or id of the user to record as the file's author.")
    ],
    data: Annotated[Base64Bytes, Field(description="The file's bytes, base64-encoded.")],
    client: TrackerClient = Depends(tracker_client),
) -> Attachment:
    """Import a file onto an issue with its original author and creation time (admin-only).

    The file travels as base64 in the request, so keep it small; for a large file run
    ``ycli tracker attachments import`` instead. ``created_at`` uses
    ``YYYY-MM-DDThh:mm:ss.sss±hhmm``. Returns the imported attachment.
    """
    return client.attachments.import_(
        issue_key,
        filename=filename,
        created_at=created_at,
        created_by=created_by,
        data=data,
    )
