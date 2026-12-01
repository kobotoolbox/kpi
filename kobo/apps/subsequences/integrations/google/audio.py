from __future__ import annotations

import hashlib
import posixpath
from datetime import timedelta

import constance
from django.conf import settings

from kobo.apps.openrosa.apps.logger.models.attachment import Attachment


class GoogleStorageAudioMixin:
    """
    Convert the audio of a submission and store it in Google Cloud Storage

    Shared by the transcription services that send audio to Google by Cloud
    Storage URI. Expects `asset`, `bucket` and `submission_root_uuid` from
    `GoogleService`.
    """

    def get_converted_audio(self, attachment: Attachment) -> tuple[bytes, timedelta]:
        """
        Converts attachment audio or video file to flac
        """

        return attachment.get_transcoded_audio('flac', include_duration=True)

    def store_file(self, content: bytes, destination_path: str) -> str:
        """
        Store temporary file. Needed to avoid limits.
        Set Life cycle expiration to delete after 1 day
        https://cloud.google.com/storage/docs/lifecycle
        """
        destination = self.bucket.blob(destination_path)
        destination.upload_from_string(
            content,
            content_type='audio/flac',
        )
        return self._get_gcs_uri(destination_path)

    def _get_attachment(self, xpath: str) -> Attachment:
        """
        Return the attachment answering the question at `xpath`

        Raises when the submission, the question or its attachment cannot be
        found, and `process_data()` turns those into a `failed` result
        """
        return self.asset.deployment.get_attachment(
            self.submission_root_uuid, self.asset.owner, xpath=xpath
        )

    @staticmethod
    def _get_gcs_uri(path: str) -> str:
        return f'gs://{settings.GS_BUCKET_NAME}/{path}'

    def _get_storage_dir(self, folder: str, xpath: str, source_lang: str) -> str:
        """
        Build the deterministic GCS directory of a submission/xpath/language

        Using a stable hash lets later requests find the same directory
        without storing a path in the database.
        """
        base_hash = hashlib.md5(
            ':'.join(
                [
                    str(self.asset.owner_id),
                    self.submission_root_uuid,
                    xpath,
                    source_lang.lower(),
                ]
            ).encode(),
            usedforsecurity=False,
        ).hexdigest()[:16]

        return posixpath.join(
            constance.config.ASR_MT_GOOGLE_STORAGE_BUCKET_PREFIX,
            folder,
            base_hash,
        )
