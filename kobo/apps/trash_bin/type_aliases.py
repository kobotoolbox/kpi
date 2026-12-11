from typing import TYPE_CHECKING, Callable, TypeAlias, TypedDict, Union

from django.db import models

if TYPE_CHECKING:
    from .models.account import AccountTrash
    from .models.attachment import AttachmentTrash
    from .models.project import ProjectTrash

# A list of object identifiers
ObjectIdentifiers: TypeAlias = list[str | int]

# Return type: a Django QuerySet and an integer (e.g., number of updated records)
UpdatedQuerySetAndCount: TypeAlias = tuple[models.QuerySet, int]

# A trash record, i.e. an instance of a trash model
TrashRecord: TypeAlias = Union['AccountTrash', 'ProjectTrash', 'AttachmentTrash']

# A trash model itself, i.e. a class that extends `BaseTrash`, e.g. for
# `.objects` operations
TrashModel: TypeAlias = type[TrashRecord]

# The trash records that a purger claims for one chunk: one account or project,
# or several attachments, all of the same trash model
ClaimedTrashRecords: TypeAlias = list[TrashRecord]

# A callback function that takes a trash record and returns nothing.
# Used to define pre-deletion or deletion logic for a specific object.
DeletionCallback: TypeAlias = Callable[[TrashRecord], None]


class AttachmentTrashDict(TypedDict):
    pk: int
    asset_id: int
    asset_uid: str
    attachment_uid: str
    attachment_basename: str


class ProjectTrashDict(TypedDict):
    pk: int
    asset_uid: str
    asset_name: str


class AccountTrashDict(TypedDict):
    pk: int
    username: str


TrashObject: TypeAlias = AccountTrashDict | ProjectTrashDict | AttachmentTrashDict
