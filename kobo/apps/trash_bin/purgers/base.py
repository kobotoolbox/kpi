from abc import ABC, abstractmethod
from enum import Enum

from django.db import models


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

    def __init__(self, objects: models.QuerySet):
        self.objects = objects

    @abstractmethod
    def process_chunk(self) -> ChunkResult:
        """
        Delete one chunk of `objects`, and return what is left to delete.
        """

        raise NotImplementedError
