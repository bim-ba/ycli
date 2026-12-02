"""The DataLens dataset as a file of `ycli sync`: its revision goes with every write."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

import ycli.cli.app as cli

RPC = "https://api.datalens.tech/rpc"
WB = "wb000000000001"
KIND = "datalens/dataset"
PATH = f"datalens/workbooks/{WB}/datasets/sales.yaml"
SOURCE = {
    "id": "src1",
    "connection_id": "cn000000000001",
    "source_type": "CH_TABLE",
    "parameters": {"db_name": "mart", "table_name": "sales"},
}
CONTENT: dict[str, Any] = {
    "description": "Sales",
    "sources": [SOURCE],
    "result_schema": [{"guid": "g1", "title": "amount", "source": "amount"}],
    # A key the document does not describe goes into the file and back as it came.
    "extract": {"mode": "disabled"},
}
# As `getDataset` answers (measured 2026-12-02): the id as `id`, the revision inside `dataset`.
DATASET: dict[str, Any] = {
    "id": "ds000000000001",
    "key": "1/sales",
    "name": "sales",
    "workbook_id": WB,
    "revId": "r1",
    "savedId": "r1",
    "publishedId": "r1",
    "dataset": {**CONTENT, "revision_id": "v1"},
    "options": {"supports_offset": True},
}


def _at(revision: str | None, **changed: Any) -> dict[str, Any]:
    """The dataset at ``revision``, with ``changed`` keys of its content."""
    return {**DATASET, "dataset": {**CONTENT, **changed, "revision_id": revision}}


@pytest.fixture(autouse=True)
def signed_in(monkeypatch):
    """DataLens takes an IAM token and a Yandex Cloud organization."""
    monkeypatch.delenv("YANDEX_ID_OAUTH_TOKEN")
    monkeypatch.setenv("YANDEX_CLOUD_IAM_TOKEN", "t")
    monkeypatch.setenv("YANDEX_CLOUD_ORGANIZATION_ID", "c")


def _run(root: Path, monkeypatch, *argv: str) -> tuple[int, list[dict], str]:
    monkeypatch.chdir(root)
    result = CliRunner().invoke(cli.app, ["-o", "json", *argv])
    listed = json.loads(result.stdout) if result.stdout.strip() else []
    return result.exit_code, listed, result.stderr


def _bodies(api, name: str) -> list[Any]:
    return [json.loads(call.content) for call in api.calls if call.url.path == f"/rpc/{name}"]


def _pulled(api, root: Path, monkeypatch, *after: dict[str, Any]) -> Path:
    """The dataset as `pull` writes it; ``after`` are what reading it answers from then on."""
    listed = {"entryId": DATASET["id"], "scope": "dataset", "type": "", "workbookId": WB}
    api.add("POST", f"{RPC}/getWorkbookEntries", json={"entries": [listed]})
    for answer in (DATASET, *after):
        api.add("POST", f"{RPC}/getDataset", json=answer)
    pulled = ["sync", "pull", f"datalens/workbooks/{WB}", "--kind", KIND]
    code, _, summary = _run(root, monkeypatch, *pulled)
    assert code == 0, summary
    return root / PATH


def _edit(file: Path) -> None:
    text = file.read_text("utf-8")
    file.write_text(text.replace("description: Sales", "description: Sales, edited"), "utf-8")


def test_pull_writes_a_dataset_with_its_revision_as_the_link(api, tmp_path, monkeypatch):
    file = _pulled(api, tmp_path, monkeypatch)
    held = yaml.safe_load(file.read_text("utf-8"))
    assert held.pop("hash")
    # The revision is the link's: it is no key of the content, where DataLens keeps it.
    assert held == {"ycli": KIND, "entryId": DATASET["id"], "revision_id": "v1", "dataset": CONTENT}
    (read,) = _bodies(api, "getDataset")
    assert read == {"datasetId": DATASET["id"], "workbookId": WB}
    (listing,) = _bodies(api, "getWorkbookEntries")
    assert (listing["workbookId"], listing["scope"]) == (WB, "dataset")
    _, after, _ = _run(tmp_path, monkeypatch, "sync", "status", "--show-unchanged")
    assert [(row["path"], row["state"]) for row in after] == [(PATH, "unchanged")]


def test_the_same_dataset_answered_in_another_key_order_is_the_same_file(
    api, tmp_path, monkeypatch
):
    """DataLens answers the keys of a field in another order on each read (measured 2026-12-02)."""
    field = CONTENT["result_schema"][0]
    shuffled = {key: field[key] for key in reversed(field)}
    _pulled(api, tmp_path, monkeypatch, _at("v1", result_schema=[shuffled]))
    again = ["sync", "pull", f"datalens/workbooks/{WB}", "--kind", KIND, "--show-unchanged"]
    code, listed, _ = _run(tmp_path, monkeypatch, *again)
    assert (code, [row["action"] for row in listed]) == (0, ["unchanged"])


def test_push_publishes_an_edit_with_the_revision_it_was_read_at(api, tmp_path, monkeypatch):
    edited = _at("v2", description="Sales, edited")
    file = _pulled(api, tmp_path, monkeypatch, DATASET, edited)
    api.add("POST", f"{RPC}/updateDataset", json={**edited, "id": None})
    _edit(file)
    code, listed, summary = _run(tmp_path, monkeypatch, "sync", "push")
    assert code == 0, summary
    assert [(row["path"], row["result"]) for row in listed] == [(PATH, "updated")]
    (sent,) = _bodies(api, "updateDataset")
    # Without the revision DataLens refuses the write (400 DATASET_REVISION_MISMATCH, measured).
    assert sent == {
        "datasetId": DATASET["id"],
        "workbookId": WB,
        "data": {
            "mode": "publish",
            "dataset": {**CONTENT, "description": "Sales, edited", "revision_id": "v1"},
        },
    }
    held = yaml.safe_load(file.read_text("utf-8"))
    assert (held["revision_id"], held["dataset"]["description"]) == ("v2", "Sales, edited")


def test_a_revision_datalens_refuses_fails_the_file_and_keeps_its_link(api, tmp_path, monkeypatch):
    """A save landing between the read and the write: DataLens refuses the revision sent."""
    file = _pulled(api, tmp_path, monkeypatch, DATASET)
    refusal = {
        "code": "ERR.DS_API.DATASET_REVISION_MISMATCH",
        "message": "Dataset revision mismatch",
    }
    api.add("POST", f"{RPC}/updateDataset", json=refusal, status=400)
    _edit(file)
    before = file.read_text("utf-8")
    code, listed, _ = _run(tmp_path, monkeypatch, "sync", "push")
    assert code == 1
    assert [(row["state"], row["result"]) for row in listed] == [("update", "failed")]
    assert "DATASET_REVISION_MISMATCH" in listed[0]["detail"]
    assert file.read_text("utf-8") == before


def test_a_new_file_creates_the_dataset_and_its_first_publish_carries_no_revision(
    api, tmp_path, monkeypatch
):
    """A dataset just created has no revision (`null`, measured), and a write without one passes."""
    new = tmp_path / PATH
    new.parent.mkdir(parents=True)
    new.write_text(yaml.safe_dump({"ycli": KIND, "dataset": CONTENT}), encoding="utf-8")
    # The reply of a create names no workbook, key or name (measured).
    created = {**_at(None), "key": None, "name": None, "workbook_id": None}
    api.add("POST", f"{RPC}/createDataset", json=created)
    api.add("POST", f"{RPC}/getDataset", json=_at(None))
    code, listed, summary = _run(tmp_path, monkeypatch, "sync", "push")
    assert code == 0, summary
    assert [(row["path"], row["result"]) for row in listed] == [(PATH, "created")]
    (sent,) = _bodies(api, "createDataset")
    assert sent == {"workbook_id": WB, "name": "sales", "dataset": CONTENT}
    held = yaml.safe_load(new.read_text("utf-8"))
    assert held["entryId"] == DATASET["id"] and "revision_id" not in held

    _edit(new)
    api.add("POST", f"{RPC}/updateDataset", json={**_at("v1"), "id": None})
    # Read once more before the write, at no revision still, then after it.
    api.add("POST", f"{RPC}/getDataset", json=_at("v1", description="Sales, edited"))
    code, listed, summary = _run(tmp_path, monkeypatch, "sync", "push")
    assert code == 0, summary
    (sent,) = _bodies(api, "updateDataset")
    assert "revision_id" not in sent["data"]["dataset"]
    assert yaml.safe_load(new.read_text("utf-8"))["revision_id"] == "v1"


def test_an_edit_over_a_new_revision_of_the_same_content_carries_that_revision(
    api, tmp_path, monkeypatch
):
    """Where DataLens still holds what the file was read from, the write goes from its revision."""
    edited = _at("v3", description="Sales, edited")
    file = _pulled(api, tmp_path, monkeypatch, _at("v2"), edited)
    api.add("POST", f"{RPC}/updateDataset", json={**edited, "id": None})
    _edit(file)
    code, listed, summary = _run(tmp_path, monkeypatch, "sync", "push")
    assert code == 0, summary
    assert [row["result"] for row in listed] == ["updated"]
    (sent,) = _bodies(api, "updateDataset")
    assert sent["data"]["dataset"]["revision_id"] == "v2"
    assert yaml.safe_load(file.read_text("utf-8"))["revision_id"] == "v3"


def test_an_edit_in_datalens_stops_the_file(api, tmp_path, monkeypatch):
    theirs = _at("v2", description="Sales, theirs")
    file = _pulled(api, tmp_path, monkeypatch, theirs)
    _edit(file)
    before = file.read_text("utf-8")
    code, listed, _ = _run(tmp_path, monkeypatch, "sync", "push")
    assert code == 8
    assert [(row["state"], row["result"]) for row in listed] == [("changed-on-server", "stopped")]
    assert _bodies(api, "updateDataset") == []
    assert file.read_text("utf-8") == before


def test_a_new_revision_with_the_same_content_is_recorded_and_nothing_is_sent(
    api, tmp_path, monkeypatch
):
    file = _pulled(api, tmp_path, monkeypatch, _at("v2"))
    code, listed, summary = _run(tmp_path, monkeypatch, "sync", "push", "--show-unchanged")
    assert code == 0, summary
    assert [(row["state"], row["result"]) for row in listed] == [("unchanged", "unchanged")]
    assert _bodies(api, "updateDataset") == []
    assert yaml.safe_load(file.read_text("utf-8"))["revision_id"] == "v2"


def test_an_unpublished_draft_stops_the_file(api, tmp_path, monkeypatch):
    """A dataset saved in DataLens and not published: publishing the file would throw it away."""
    file = _pulled(api, tmp_path, monkeypatch, {**DATASET, "savedId": "d1"})
    _edit(file)
    code, listed, _ = _run(tmp_path, monkeypatch, "sync", "push")
    assert code == 8
    assert [(row["state"], row["result"]) for row in listed] == [("changed-on-server", "stopped")]
    assert listed[0]["detail"] == "unpublished draft in DataLens; publish or discard it first"
    assert _bodies(api, "updateDataset") == []


def test_a_revision_written_into_the_content_makes_the_file_unreadable(api, tmp_path, monkeypatch):
    """The revision is the link's: one typed into the content would be sent as the lock."""
    file = _pulled(api, tmp_path, monkeypatch)
    held = yaml.safe_load(file.read_text("utf-8"))
    held["dataset"]["revision_id"] = "v9"
    file.write_text(yaml.safe_dump(held), "utf-8")
    _, listed, _ = _run(tmp_path, monkeypatch, "sync", "status")
    assert [row["state"] for row in listed] == ["unreadable"]
    assert "dataset.revision_id" in listed[0]["detail"]


def test_prune_reads_the_dataset_in_its_workbook_then_deletes_it(api, tmp_path, monkeypatch):
    file = _pulled(api, tmp_path, monkeypatch)
    for command in (["init", "-q"], ["add", "."]):
        subprocess.run(["git", *command], cwd=tmp_path, check=True)
    commit = ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "pulled"]
    subprocess.run(["git", *commit], cwd=tmp_path, check=True)
    file.unlink()
    api.add("POST", f"{RPC}/deleteDataset", json={})
    code, listed, summary = _run(tmp_path, monkeypatch, "--yes", "sync", "push", "--prune", "HEAD")
    assert code == 0, summary
    assert [(row["path"], row["result"]) for row in listed] == [(PATH, "deleted")]
    assert _bodies(api, "deleteDataset") == [{"datasetId": DATASET["id"]}]
    assert _bodies(api, "getDataset")[-1] == {"datasetId": DATASET["id"], "workbookId": WB}


def test_sync_kinds_says_the_server_checks_the_revision():
    result = CliRunner().invoke(cli.app, ["-o", "json", "sync", "kinds"])
    (listed,) = [row for row in json.loads(result.stdout) if row["name"] == KIND]
    assert listed["operations"] == ["read", "find", "create", "update", "delete"]
    assert listed["version"] == "sent with the write: the server refuses a stale one"
