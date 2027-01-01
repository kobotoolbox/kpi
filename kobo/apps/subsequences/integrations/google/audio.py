from __future__ import annotations

import hashlib
import posixpath

import constance
from django.conf import settings
from google.api_core.exceptions import GoogleAPIError, NotFound, RetryError

from kobo.apps.openrosa.apps.logger.models.attachment import Attachment
from kpi.utils.ffmpeg import convert_to_flac
from ...constants import GCS_UPLOAD_CHUNK_SIZE
from ...exceptions import ChunkStorageError, ChunkStorageRefusedError


class GoogleStorageAudioMixin:
    """
    Convert the audio of a submission and store it in Google Cloud Storage

    Shared by the transcription services that send audio to Google by Cloud
    Storage URI. Expects `asset`, `bucket` and `submission_root_uuid` from
    `GoogleService`.
    """

    # Folder of the bucket prefix the service keeps its files in. Must be set
    # by the inherited service class
    STORAGE_FOLDER = None

    def convert_audio_to_file(self, attachment: Attachment, output_path: str) -> float:
        """
        Convert the attachment to a FLAC file at `output_path`, and return its
        duration in seconds, for a recording sent to Google whole
        """

        return convert_to_flac(
            attachment.absolute_path,
            output_path,
            timeout=settings.TRANSCRIPTION_SILENCE_DETECT_TIMEOUT,
        )

    def delete_chunk_files(self, file_paths: list[str]) -> None:
        """
        Delete the folder each chunk file is in

        A chunk's folder holds its audio file and whatever the service saved
        next to it (e.g. the results of every attempt), so emptying the folder
        removes both.

        The folder is taken from the saved path, not from the settings, so it
        is still found if `ASR_MT_GOOGLE_STORAGE_BUCKET_PREFIX` changes while
        the run is going.
        """

        folders = {
            posixpath.dirname(file_path.removeprefix('gs://').partition('/')[2])
            for file_path in file_paths
        }
        for folder in sorted(folders):
            if not folder:
                # A file at the root of the bucket: its folder is the whole
                # bucket, never deleted
                continue
            # Within the folder only: a bare prefix would also match its
            # siblings sharing the same start
            for blob in self.bucket.list_blobs(prefix=f'{folder}/'):
                try:
                    blob.delete()
                except NotFound:
                    # Deleted meanwhile, e.g. by another caller ending the run
                    pass

    def store_chunk_file(self, local_path: str, version_uuid: str, index: int) -> str:
        """
        Upload one chunk of a long recording to GCS, where the service reads
        it, and return its `gs://` URI

        Streamed from disk rather than loaded into memory. Chunks live under
        `chunks/<version_uuid>/`, apart from the whole-file paths. They are
        deleted once the run ends (`delete_chunk_files()`), and whatever that
        misses by the same bucket lifecycle rule as every other input
        """

        destination_path = posixpath.join(
            constance.config.ASR_MT_GOOGLE_STORAGE_BUCKET_PREFIX,
            self.STORAGE_FOLDER,
            'chunks',
            version_uuid,
            f'{index:03d}.flac',
        )
        try:
            return self.store_file(local_path, destination_path)
        except RetryError as err:
            # The client already retried what may pass (timeouts, lost
            # connections, 429 and 5xx responses) until its deadline, then
            # raised this: storage may be back by the next poll
            raise ChunkStorageError(str(err)) from err
        except GoogleAPIError as err:
            # Anything else is a refusal (permissions, missing bucket, etc.)
            # that the next poll would meet again
            raise ChunkStorageRefusedError(str(err)) from err

    def store_file(self, local_path: str, destination_path: str) -> str:
        """
        Upload the FLAC file at `local_path`, and return its `gs://` URI

        Google only reads long audio from Cloud Storage. The bucket needs a
        lifecycle rule that deletes these temporary files after 1 day
        https://cloud.google.com/storage/docs/lifecycle
        """

        self.bucket.blob(
            destination_path, chunk_size=GCS_UPLOAD_CHUNK_SIZE
        ).upload_from_filename(local_path, content_type='audio/flac')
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

    def _get_storage_dir(self, xpath: str, source_lang: str) -> str:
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
            self.STORAGE_FOLDER,
            base_hash,
        )
