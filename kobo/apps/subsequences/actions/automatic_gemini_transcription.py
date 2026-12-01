from ..integrations.gemini.gemini_transcribe import GeminiTranscriptionService
from ..type_aliases import NLPExternalServiceClass
from .automatic_transcription import BaseAutomaticTranscriptionAction


class AutomaticGeminiTranscriptionAction(BaseAutomaticTranscriptionAction):

    ID = 'automatic_gemini_transcription'
    SERVICE_CODE = GeminiTranscriptionService.SERVICE_CODE

    def get_nlp_service_class(self) -> NLPExternalServiceClass:
        return GeminiTranscriptionService
