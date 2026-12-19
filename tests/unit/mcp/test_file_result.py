"""How a downloaded file becomes the answer of a tool (``ycli.yandex.mcp.file_result``)."""

import base64
import re

import pytest
from fastmcp.exceptions import ToolError
from mcp.types import BlobResourceContents, EmbeddedResource, TextContent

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


PDF = b"%PDF-1.7 a long file"  # 20 bytes: three parts of 8


def _text(answer) -> str:
    """The line before the file."""
    line = answer.content[0]
    assert isinstance(line, TextContent)
    return line.text


def _blob(answer) -> tuple[str | None, bytes]:
    """The type and the bytes of the file block of a part."""
    file = answer.content[1]
    assert isinstance(file, EmbeddedResource)
    assert isinstance(file.resource, BlobResourceContents)
    return file.resource.mime_type, base64.b64decode(file.resource.blob)


def test_a_file_bigger_than_one_answer_comes_in_parts():
    answer = file_result(Download(PDF, filename="big.pdf"), limit=8)
    assert _text(answer).startswith("big.pdf (application/pdf, 20 bytes) comes in 3 parts")
    assert "This is part 1 of 3 (bytes 0-7). Call this tool again with part=2" in _text(answer)
    assert _blob(answer) == ("application/octet-stream", PDF[:8])
    # A file of no type the name or the sender gives is said to be one of unknown type.
    unknown = _text(file_result(b"0123456789", limit=8))
    assert unknown.startswith("file (application/octet-stream, 10 bytes) comes in 2 parts")


@pytest.mark.parametrize(
    "data",
    [
        Download(PDF, filename="big.pdf"),  # a server that takes no range sends it whole
        Download(PDF[16:], filename="big.pdf", start=16, total=20),  # one that does
    ],
)
def test_a_later_part_is_cut_out_of_the_whole_or_taken_as_sent(data):
    answer = file_result(data, limit=8, part=3)
    assert _blob(answer)[1] == PDF[16:]
    assert "This is part 3 of 3 (bytes 16-19). It is the last one: join" in _text(answer)


@pytest.mark.parametrize(
    ("data", "part", "message"),
    [
        (Download(PDF, filename="big.pdf"), 4, "big.pdf is 20 bytes, 3 part(s) of 8: no part 4."),
        (Download(b"x", filename="one.txt"), 2, "one.txt is 1 bytes, 1 part(s) of 8: no part 2."),
        (
            Download(PDF[:8], filename="big.pdf", start=0, total=20),
            2,
            "the server sent bytes 0-7 of big.pdf, not part 2",
        ),
        (
            Download(PDF[16:], filename="big.pdf", start=16, total=20),
            2,
            "the server sent bytes 16-19 of big.pdf, not part 2",
        ),
    ],
)
def test_a_part_the_file_has_not_or_the_server_did_not_send_is_refused(data, part, message):
    with pytest.raises(ToolError, match=re.escape(message)):
        file_result(data, limit=8, part=part)
