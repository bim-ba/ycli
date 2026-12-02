"""A dataset as a file: ``datalens/workbooks/<workbook>/datasets/<name>.yaml``, published.

DataLens answers the id of a dataset as ``id``, keeps its revision inside the content and takes
both inside the body of a write, so the operations of the kind are built here on those of
``endpoints.py``.
"""

import json
from dataclasses import replace
from typing import TYPE_CHECKING, Annotated, Any

from pydantic import Field

from ycli.yandex.core.endpoint import Endpoint, Paged
from ycli.yandex.datalens import workbooks
from ycli.yandex.datalens.datasets import endpoints
from ycli.yandex.datalens.datasets.models import (
    Dataset,
    DatasetContent,
    DatasetEntry,
    DatasetFileContent,
    DatasetUpdate,
)
from ycli.yandex.datalens.workbook_entries import unpublished_draft
from ycli.yandex.datalens.workbooks import endpoints as workbook_endpoints
from ycli.yandex.datalens.workbooks.models import EntriesPage, WorkbookEntry
from ycli.yandex.sync.document import Link, as_sent
from ycli.yandex.sync.formats import YAMLFile
from ycli.yandex.sync.kind import Kind, SentVersion
from ycli.yandex.sync.marks import Container, Identity, Version

if TYPE_CHECKING:
    import httpx2


class DatasetLink(Link):
    """What ties the file of a dataset to its dataset."""

    entry_id: Annotated[str | None, Identity()] = Field(
        default=None, alias="entryId", description="Id of the dataset."
    )
    revision_id: Annotated[str | None, Version()] = Field(
        default=None, description="The revision it was read at, which a write carries."
    )


def in_key_order(value: Any) -> Any:
    """``value`` with the keys of every mapping in it sorted, at any depth.

    Args:
        value: What a reply holds, read from JSON.

    Returns:
        The same values, every mapping in the order of its keys.

    Examples:
        >>> in_key_order({"title": "a", "cast": "date", "items": [{"b": 1, "a": 2}]})
        {'cast': 'date', 'items': [{'a': 2, 'b': 1}], 'title': 'a'}
    """
    if isinstance(value, dict):
        return {key: in_key_order(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [in_key_order(item) for item in value]
    return value


def as_dataset_entry(request: Endpoint[Any]) -> Endpoint[DatasetEntry]:
    """``request`` with its reply read as the entry: its id and its revision lifted to the link.

    Args:
        request: A read or a write of one dataset, which answers the dataset.

    Returns:
        The same request; its reply is the entry.

    Examples:
        >>> import httpx2
        >>> reply = {"id": "ds1", "name": "sales", "dataset": {"revision_id": "v1"}}
        >>> entry = as_dataset_entry(endpoints.delete("ds1")).parse(
        ...     httpx2.Response(200, json=reply)
        ... )
        >>> entry.entry_id, entry.revision_id, entry.name, entry.dataset.revision_id
        ('ds1', 'v1', 'sales', None)
        >>> sent = httpx2.Request("POST", "https://api.datalens.tech/rpc/deleteDataset")
        >>> as_dataset_entry(endpoints.delete("ds1")).parse(
        ...     httpx2.Response(200, json=["no dataset"], request=sent)
        ... )
        Traceback (most recent call last):
            ...
        ycli.yandex.errors.YandexUnexpectedReplyError: the reply to POST rpc/deleteDataset ...
    """

    def parse(response: "httpx2.Response") -> DatasetEntry:
        held = json.loads(response.content)
        if not isinstance(held, dict) or not isinstance(held.get("dataset") or {}, dict):
            # Read as it came, a reply that holds no dataset fails as an unexpected one.
            return DatasetEntry.model_validate(held)
        # DataLens answers the keys of a field in another order on each read (measured
        # 2026-12-02): sorted, the same dataset is the same file.
        dataset = in_key_order(held.get("dataset") or {})
        revision = dataset.pop("revision_id", None)
        lifted = {"entryId": held.get("id"), "revision_id": revision, "dataset": dataset}
        return DatasetEntry.model_validate(held | lifted)

    return replace(request, response_type=DatasetEntry, parser=parse)


def find(
    workbook_id: Annotated[str, Container(workbooks)],
) -> Paged[EntriesPage, WorkbookEntry]:
    """The datasets of a workbook."""
    return workbook_endpoints.entries_list(
        workbook_id,
        include_permissions_info=None,
        only_my=None,
        created_by=None,
        scope="dataset",
        order_by=None,
        filters=None,
    )


def read(
    workbook_id: Annotated[str, Container(workbooks)], entry_id: Annotated[str, Identity()]
) -> Endpoint[DatasetEntry]:
    """The published dataset, read in its workbook."""
    return as_dataset_entry(endpoints.get(entry_id, workbook_id=workbook_id, rev_id=None))


def create(
    workbook_id: Annotated[str, Container(workbooks)], body: DatasetEntry
) -> Endpoint[DatasetEntry]:
    """A new dataset in the workbook, under the name of its file."""
    request = endpoints.create(
        DatasetContent.model_validate(as_sent(body.dataset)),
        collection_id=None,
        created_via=None,
        dir_path=None,
        name=body.name,
        options=None,
        preview=None,
        published_id=None,
        rev_id=None,
        saved_id=None,
        workbook_id=workbook_id,
    )
    return as_dataset_entry(request)


def update(
    workbook_id: Annotated[str, Container(workbooks)],
    entry_id: Annotated[str, Identity()],
    body: DatasetFileContent,
    *,
    revision_id: Annotated[str | None, Version()],
) -> Endpoint[Dataset]:
    """The dataset, published as the file holds it, at the revision DataLens checks."""
    dataset = DatasetContent.model_validate(as_sent(body.dataset) | {"revision_id": revision_id})
    data = DatasetUpdate(dataset=dataset, mode="publish")
    return endpoints.update(entry_id, data=data, workbook_id=workbook_id)


DATASET = Kind(
    name="datalens/dataset",
    layout=YAMLFile(),
    link=DatasetLink,
    content=DatasetFileContent,
    find=find,
    read=read,
    create=create,
    update=update,
    delete=endpoints.delete,
    # DataLens refuses a write whose `dataset.revision_id` is not the current one
    # (400 ERR.DS_API.DATASET_REVISION_MISMATCH, measured 2026-12-02).
    version=SentVersion(),
    # A publish of the file would throw away a draft somebody saved in DataLens since.
    holds=unpublished_draft,
)
