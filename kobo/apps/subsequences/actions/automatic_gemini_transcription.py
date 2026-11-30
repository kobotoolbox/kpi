from ..integrations.gemini.gemini_transcribe import (
    MAX_AUDIO_LENGTH,
    GeminiTranscriptionService,
)
from ..type_aliases import NLPExternalServiceClass
from .automatic_transcription import BaseAutomaticTranscriptionAction


class AutomaticGeminiTranscriptionAction(BaseAutomaticTranscriptionAction):

    ID = 'automatic_gemini_transcription'
    SERVICE_CODE = GeminiTranscriptionService.SERVICE_CODE

    def get_nlp_service_class(self) -> NLPExternalServiceClass:
        return GeminiTranscriptionService

    @property
    def chunk_hard_limit_seconds(self) -> float:
        # A minute under the model's limit leaves a margin for a recording
        # that turns out slightly longer than ffprobe reported
        return MAX_AUDIO_LENGTH.total_seconds() - 60
