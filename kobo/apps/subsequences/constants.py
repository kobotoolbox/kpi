from django.db import models

SUBMISSION_UUID_FIELD = 'meta/rootUuid'  # FIXME: import from elsewhere
SUPPLEMENT_KEY = '_supplementalDetails'  # leave unchanged for backwards compatibility
SORT_BY_DATE_FIELD = '_sortByDate'
# Internal arbitration marker flagging a deletion candidate; always popped
# before output
DELETED_FIELD = '_deleted'

# Could allow more types in the future? See
# formpack.utils.replace_aliases.MEDIA_TYPES
TEXT_SOURCE_TYPE = 'text'
IMAGE_SOURCE_TYPE = 'image'
TRANSCRIBABLE_SOURCE_TYPES = ['audio', 'video', 'background-audio']
TRANSLATABLE_SOURCE_TYPES = TRANSCRIBABLE_SOURCE_TYPES + [TEXT_SOURCE_TYPE]
QUAL_SOURCE_TYPES = TRANSLATABLE_SOURCE_TYPES + [IMAGE_SOURCE_TYPE]

# `_actionId` value of the synthetic dependency attached when the source is read
# straight from a `text` survey question rather than from a transcript.
DEPENDENCY_SOURCE_SUBMISSION = 'submission'
# Field name shared with `BaseAction.ACTION_ID_FIELD`, duplicated here so the
# Google integration can read it without importing the actions package (which
# would create an import cycle: actions import integrations).
DEPENDENCY_ACTION_ID_FIELD = '_actionId'

SUBSEQUENCES_ASYNC_CACHE_KEY = 'subsequences'

# Google speech api limits audio to ~480 Minutes*
# Processing time is not audio length, but it's an estimate
GOOGLE_CACHE_TIMEOUT = 28800  # 8 hours

# Size of each piece a file is uploaded to Google Cloud Storage in (not the
# chunks a long recording is cut into). The client holds one piece in memory at
# a time, 100 MiB by default: enough to run a Celery worker out of memory. The
# stored file is the same. Must be a multiple of 256 KiB
GCS_UPLOAD_CHUNK_SIZE = 16 * 1024 * 1024

# Name of the unique constraint on `TranscriptionChunk`, also how a worker
# recognises that another one saved the same run's chunks first
UNIQUE_TRANSCRIPTION_CHUNK_PER_VERSION = 'unique_transcription_chunk_per_version'

# Errors of a long recording transcribed in chunks (see
# `utils/chunked_transcription.py`). The user never learns the recording was
# cut, so what they see never mentions chunks. The real reason of a failure is
# kept on the chunk's row and in the logs, for support
TRANSCRIPTION_FAILED_ERROR = (
    'Transcription failed: the audio could not be transcribed. '
    'Please try again later.'
)
CANCELLED_ERROR = 'Transcription cancelled'
# Only saved on the row of a chunk that took too long, never shown to the user
TIMED_OUT_ERROR = 'Not transcribed within TRANSCRIPTION_CHUNK_TIMEOUT'

# How long the "I am charging this run" cache lock lives, in seconds. It only
# has to outlive every poll that could still try to charge the run, and polls
# give up on a run after about 8 hours: one day is plenty
CHARGE_LOCK_TIMEOUT = 24 * 60 * 60

SCHEMA_VERSIONS = [
    '20250820',
    None,
]

QUESTION_TYPE_NOTE = 'qualNote'
QUESTION_TYPE_TEXT = 'qualText'
QUESTION_TYPE_TAGS = 'qualTags'
QUESTION_TYPE_SELECT_ONE = 'qualSelectOne'
QUESTION_TYPE_SELECT_MULTIPLE = 'qualSelectMultiple'
QUESTION_TYPE_INTEGER = 'qualInteger'
QUESTION_TYPE_VERIFICATION = 'qualVerification'
QUESTION_TYPE_SOURCE = 'qualSource'

SOURCE_TYPE_MANUAL = 'manual'
SOURCE_TYPE_AUTOMATIC = 'generated with AI'

SELECT_QUESTIONS = [QUESTION_TYPE_SELECT_MULTIPLE, QUESTION_TYPE_SELECT_ONE]


class Action(models.TextChoices):
    MANUAL_TRANSCRIPTION = 'manual_transcription'
    MANUAL_TRANSLATION = 'manual_translation'
    AUTOMATIC_GOOGLE_TRANSLATION = 'automatic_google_translation'
    AUTOMATIC_GOOGLE_TRANSCRIPTION = 'automatic_google_transcription'
    AUTOMATIC_GEMINI_TRANSCRIPTION = 'automatic_gemini_transcription'
    MANUAL_QUAL = 'manual_qual'
    AUTOMATIC_BEDROCK_QUAL = 'automatic_bedrock_qual'


class TranscriptionChunkStatus(models.TextChoices):
    """
    Where one chunk of a long recording stands, see `TranscriptionChunk`

    Here rather than in `models.py`, so that modules the models import back,
    such as `utils.chunked_transcription`, can import it at module level
    """

    PENDING = 'pending'
    IN_PROGRESS = 'in_progress'
    COMPLETE = 'complete'
    FAILED = 'failed'
    CANCELLED = 'cancelled'
