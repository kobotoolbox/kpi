from ..integrations.google.google_transcribe import GoogleTranscriptionService
from ..type_aliases import NLPExternalServiceClass
from .automatic_transcription import BaseAutomaticTranscriptionAction


class AutomaticGoogleTranscriptionAction(BaseAutomaticTranscriptionAction):

    ID = 'automatic_google_transcription'
    SERVICE_CODE = GoogleTranscriptionService.SERVICE_CODE

    def get_nlp_service_class(self) -> NLPExternalServiceClass:
        return GoogleTranscriptionService
