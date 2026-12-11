from __future__ import annotations

from abc import ABC, abstractmethod
from enum import Enum
from typing import TYPE_CHECKING

from django.db import models

if TYPE_CHECKING:
    from ..models.base import BaseTrash


class ChunkResult(Enum):
    """
    What is left to delete after one chunk of a purge
    """

    # The objects are not all deleted yet, the next claim deletes one more chunk
    MORE_TO_DO = 'more_to_do'
    # The objects are all deleted
    DONE = 'done'
    # Only children that have their own trash record are left, and none of
    # those records is failed: the purgers of these records delete them
    WAITING_FOR_CHILDREN = 'waiting_for_children'
    # Only children that have their own trash record are left, and at least
    # one of those records is failed
    CHILD_FAILED = 'child_failed'


class BasePurger(ABC):
    """
    Delete the objects of claimed trash records, one chunk per call of
    `process_chunk()`.
    """

    # Trash model whose records this purger deletes the objects of, if any
    trash_model: type[BaseTrash] | None = None

    def __init_subclass__(cls, **kwargs):
        """
        Register the purger as the `purger_class` of its `trash_model`.

        Only the class that declares `trash_model` registers itself: a
        subclass of a purger must not take its place.
        """

        super().__init_subclass__(**kwargs)
        if 'trash_model' in cls.__dict__ and cls.trash_model is not None:
            cls.trash_model.purger_class = cls

    def __init__(self, objects: models.QuerySet):
        self.objects = objects

    @abstractmethod
    def process_chunk(self) -> ChunkResult:
        """
        Delete one chunk of `objects`, and return what is left to delete.
        """

        raise NotImplementedError
