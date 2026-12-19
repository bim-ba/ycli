"""Wiki MCP behaviour a contract case cannot express: how a download is handed over."""

import base64

from fastmcp import Client

from tests.full_server import mcp
from tests.hosts import WIKI_BASE as BASE

PDF = b"%PDF-1.7 protocol"
# What Wiki sends with an attachment: its type, and its Cyrillic name in RFC 5987 form.
SENT = {
    "Content-Type": "application/pdf",
    "Content-Disposition": "attachment; "
    "filename*=UTF-8''%D0%BF%D1%80%D0%BE%D1%82%D0%BE%D0%BA%D0%BE%D0%BB.pdf",
}


async def test_a_download_names_the_file_as_the_api_sent_it(api):
    api.add("GET", f"{BASE}/pages/7/attachments/9/download", content=PDF, headers=SENT)
    async with Client(mcp) as client:
        result = await client.call_tool("wiki_attachments_download", {"page_id": 7, "file_id": 9})
    line, file = result.content
    named = f"протокол.pdf (application/pdf, {len(PDF)} bytes)"
    assert line.text == f"{named} is attached to this answer."
    assert (file.type, file.resource.mime_type) == ("resource", "application/pdf")
    assert base64.b64decode(file.resource.blob) == PDF


async def test_a_missing_preview_is_not_handed_over_as_an_image(api):
    """Wiki labels the placeholder ``image/png`` while its body is base64 text: no image."""
    placeholder = base64.b64encode(b"\x89PNG\r\n\x1a\n1px")
    api.add(
        "GET",
        f"{BASE}/pages/7/attachments/9/preview",
        content=placeholder,
        headers={"Content-Type": "image/png"},
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "wiki_attachments_previews_download", {"page_id": 7, "file_id": 9}
        )
    line, file = result.content
    assert line.text.startswith("file (application/octet-stream, ")
    assert (file.type, file.resource.mime_type) == ("resource", "application/octet-stream")


async def test_a_file_bigger_than_one_answer_comes_in_parts(api, monkeypatch):
    """Each part asks for its own bytes (HTTP Range); a whole file sent has the part cut out."""
    monkeypatch.setenv("YCLI__HTTP__MAX_TOOL_FILE_BYTES", "8")
    url = f"{BASE}/pages/7/attachments/9/download"
    api.add("GET", url, content=PDF, headers=SENT)
    ranged = {**SENT, "Content-Range": f"bytes 8-15/{len(PDF)}"}
    api.add("GET", url, status=206, content=PDF[8:16], headers=ranged)
    arguments = {"page_id": 7, "file_id": 9}
    async with Client(mcp) as client:
        first = await client.call_tool("wiki_attachments_download", arguments)
        second = await client.call_tool("wiki_attachments_download", {**arguments, "part": 2})
    assert "протокол.pdf (application/pdf, 17 bytes) comes in 3 parts" in first.content[0].text
    blobs = [base64.b64decode(answer.content[1].resource.blob) for answer in (first, second)]
    assert blobs == [PDF[:8], PDF[8:16]]
    assert [call.headers.get("Range") for call in api.calls] == ["bytes=0-7", "bytes=8-15"]
