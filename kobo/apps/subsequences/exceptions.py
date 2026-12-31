from django.utils.translation import gettext as t


class AnalysisQuestionNotFound(Exception):
    """
    Raised when the uuid for automatic qual analysis is not found in the manual params
    """

    pass


class AnalysisQuestionIncorrectlyConfigured(Exception):
    """
    Raised when the question corresponding to the uuid for automatic qual analysis
    is incorrectly configured in the manual params
    """
    pass


class ChunkStorageError(Exception):
    """
    Raised by a transcription engine when a chunk file cannot be stored, for
    a reason that may pass (storage unreachable, timeout, etc.)
    """


class ChunkStorageRefusedError(Exception):
    """
    Raised by a transcription engine when storage refuses a chunk file, for a
    reason that trying again will not change (permissions, missing bucket,
    etc.)
    """


class GoogleCloudStorageBucketNotFound(Exception):

    pass


class GoogleTranscriptionServiceNotConfigured(Exception):
    """
    Raised when the Google transcription service record is missing
    """

    pass


class ServiceQuotaExceededError(Exception):
    """
    Raised when an NLP service rejects or would reject a request due to quota
    """

    def __init__(self, retry_after: int = 100):
        self.retry_after = retry_after
        super().__init__(f'Service quota exceeded. Retry after {retry_after} seconds.')


class PolledRunNotInProgressError(Exception):
    """
    Raised to a poll whose run is no longer the action's latest version still
    `in_progress`

    `run_ended` tells that the latest version is the run's own result, as
    opposed to a later run or anything else that replaced it
    """

    def __init__(self, run_ended: bool):
        self.run_ended = run_ended
        super().__init__(
            'The run has ended' if run_ended else 'The run is no longer the latest'
        )


class SubsequenceDeletionError(Exception):
    """Raised when attempting to delete a value that doesn't exist."""

    pass


class DependencyNotFound(Exception):
    pass


class InvalidAction(Exception):
    """
    The referenced action does not exist or was not configured for the given
    question XPath at the asset level
    """

    pass


class InvalidImageFile(Exception):
    pass


class InvalidImageDimensions(Exception):
    """
    Raised when an image cannot be rescaled to below the maximum size while
    preserving the aspect ratio
    """

    pass


class InvalidXPath(Exception):
    """
    The referenced question XPath was not configured for supplemental data at
    the asset level
    """

    pass


class ManualQualNotFound(DependencyNotFound):
    pass


class SubsequenceAcceptanceError(Exception):
    pass


class SubsequenceTimeoutError(Exception):
    pass


class SubsequenceVerificationError(Exception):
    pass


class SupplementMigrationInProgress(Exception):
    """
    Raised when submission supplement data has not yet been migrated to the
    current schema version. The long-running migration is responsible for
    the migration. Retry the operation once the migration has completed.
    """


class TranscriptionNotFound(DependencyNotFound):
    def __init__(
        self,
        message=(
            'No accepted transcription found. '
            'Accept the transcription before running translation.'
        )
    ):
        super().__init__(message)


class InvalidSourceLanguage(Exception):
    """
    Raised when a translation request has an unusable `source_language`
    """


class SourceLanguageNotFound(DependencyNotFound):
    """
    Raised when translating a text response without its source language
    """

    def __init__(self, message=None):
        # Translated when raised, so it's in the language of the request
        super().__init__(
            message
            or t('The source language is required to translate a text response.')
        )


class TranscriptIncompleteError(Exception):
    """
    Raised when a transcription service stopped before the end of the audio
    """


class TranscriptionResultNotFound(Exception):
    """
    Raised when no transcription output files are found in GCS
    """
    pass


class TranslationResultNotFound(Exception):
    """
    Raised when no translation output files are found in GCS
    """
    pass
