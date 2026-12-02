"""DataLens dataset models: the public names of the generated classes this resource uses."""

from pydantic import ConfigDict, Field

from ycli.yandex.datalens.schemas.data import GetDatasetDataRequestFiltersItem as DataFilter
from ycli.yandex.datalens.schemas.data import GetDatasetDataRequestParamsItem as DataParameter
from ycli.yandex.datalens.schemas.data import GetDatasetDataRequestSortItem as DataSort
from ycli.yandex.datalens.schemas.data import GetDatasetDataResponse as DatasetData
from ycli.yandex.datalens.schemas.dataset import DatasetContentInternal as DatasetContent
from ycli.yandex.datalens.schemas.dataset import DatasetRead as Dataset
from ycli.yandex.datalens.schemas.dataset import DatasetUpdate, DatasetValidate
from ycli.yandex.datalens.schemas.dataset import Options as DatasetOptions
from ycli.yandex.datalens.workbook_entries import EntryInWorkbook
from ycli.yandex.models import RequestBody


class DatasetContentWithoutRevision(DatasetContent):
    """What a dataset holds as its file keeps it: its revision is the file's link, not content.

    It stays open as the generated content is: DataLens answers keys its document does not
    describe (``extract``, ``query_settings``), and they go back as they came.
    """

    revision_id: None = Field(
        default=None, description="The file's link, never content: a write carries it."
    )


class DatasetFileContent(RequestBody):
    """What the file of a dataset holds: what ``updateDataset`` takes of its ``data``.

    ``mode`` is the kind's (a push publishes), the revisions are the link's, and ``options``
    is what the editor may do with the dataset, which the server works out.
    """

    dataset: DatasetContentWithoutRevision = Field(
        description="Its sources, their joins and its fields with their guids."
    )


class DatasetEntry(EntryInWorkbook, DatasetFileContent):
    """A dataset of a workbook as its file reads it: the content, the link, the name.

    DataLens answers the id of a dataset as ``id`` and its revision inside the content; both
    are lifted to the link's keys when the reply is read.
    """

    model_config = ConfigDict(extra="allow")

    revision_id: str | None = Field(
        default=None,
        description="The revision of the content: DataLens refuses a write that carries another.",
    )


__all__ = [
    "DataFilter",
    "DataParameter",
    "DataSort",
    "Dataset",
    "DatasetContent",
    "DatasetContentWithoutRevision",
    "DatasetData",
    "DatasetEntry",
    "DatasetFileContent",
    "DatasetOptions",
    "DatasetUpdate",
    "DatasetValidate",
]
