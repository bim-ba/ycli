"""How a downloaded file becomes the answer of a tool (``ycli.yandex.mcp.file_result``)."""

import base64

import pytest
from fastmcp.exceptions import ToolError
from mcp.types import TextContent

import ycli.yandex.mcp as shared
from ycli.yandex.core.endpoint import Download
from ycli.yandex.mcp import file_result

JPEG = b"\xff\xd8\xff\xe0 a photo"


def _shape(answer) -> tuple[str, str, bytes]:
    """The kind of the file block, its type and its bytes."""
    _, file = answer.content
    if file.type == "image":
        return file.type, file.mime_type, base64.b64decode(file.data)
    return file.type, file.resource.mime_type, base64.b64decode(file.resource.blob)


def test_an_image_a_model_reads_is_handed_over_as_an_image():
    assert _shape(file_result(JPEG, limit=100, name="photo.jpg")) == ("image", "image/jpeg", JPEG)


def test_an_image_too_big_for_an_image_block_goes_as_a_file(monkeypatch):
    monkeypatch.setattr(shared, "IMAGE_BLOCK_BYTES", len(JPEG) - 1)
    assert _shape(file_result(JPEG, limit=100)) == ("resource", "image/jpeg", JPEG)


@pytest.mark.parametrize(
    ("data", "name", "mime_type"),
    [
        # A sender that says nothing of the file: the name says it.
        (Download(b"a,b", content_type="application/octet-stream"), "plan.csv", "text/csv"),
        (Download(b"a,b", content_type="binary/octet-stream"), "plan.csv", "text/csv"),
        # Nothing says it.
        (b"\x00\x01", None, "application/octet-stream"),
        # The type the API sent wins over the name.
        (Download(b"<svg/>", content_type="image/svg+xml"), "logo.txt", "image/svg+xml"),
    ],
)
def test_the_type_is_the_senders_else_the_names_else_unknown(data, name, mime_type):
    assert _shape(file_result(data, limit=100, name=name))[1] == mime_type


def test_the_line_names_the_file_by_the_given_name_before_the_sent_one():
    answer = file_result(Download(b"x", filename="sent.txt"), limit=100, name="given.txt")
    line = answer.content[0]
    assert isinstance(line, TextContent)
    assert line.text == "given.txt (text/plain, 1 bytes) is attached to this answer."


def test_a_file_over_the_limit_is_refused_by_name():
    with pytest.raises(ToolError, match=r"^big\.pdf is 4 bytes, more than a tool hands over \(3,"):
        file_result(Download(b"%PDF", filename="big.pdf"), limit=3)
