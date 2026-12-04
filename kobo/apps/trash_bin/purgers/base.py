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
