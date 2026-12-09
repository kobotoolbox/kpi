from unittest.mock import MagicMock

import boto3
import pytest
from azure.storage.blob import PartialBatchErrorException
from botocore.stub import Stubber
from django.test import SimpleTestCase
from moto import mock_aws
from storages.backends.azure_storage import AzureStorage

from kobo.apps.storage_backends.s3boto3 import S3Boto3Storage
from kpi.exceptions import BulkDeleteError, S3DeleteError
from kpi.utils.storage import bulk_delete_files, delete_files_page

BUCKET_NAME = 'kpi-test-bucket'


class BulkDeleteFilesAzureTestCase(SimpleTestCase):

    def setUp(self):
        self.storage = MagicMock(spec=AzureStorage)
        self.storage.location = 'media'
        self.delete_blobs = self.storage.client.delete_blobs

    def test_ignores_deleted_and_missing_blobs(self):
        self.delete_blobs.side_effect = self._partial_batch_error(202, 404)

        bulk_delete_files(['a/file.jpg', 'a/missing.jpg'], self.storage)

        self.delete_blobs.assert_called_once_with(
            'media/a/file.jpg', 'media/a/missing.jpg'
        )

    def test_raises_with_the_paths_of_the_blobs_in_error(self):
        self.delete_blobs.side_effect = self._partial_batch_error(202, 403, 404)

        with pytest.raises(BulkDeleteError) as exc_info:
            bulk_delete_files(
                ['a/file.jpg', 'a/denied.jpg', 'a/missing.jpg'], self.storage
            )

        assert exc_info.value.paths == ['a/denied.jpg']
        assert 'media/a/denied.jpg (403)' in str(exc_info.value)

    def _partial_batch_error(self, *status_codes) -> PartialBatchErrorException:
        """
        Return the error that Azure raises for a batch, with one part per blob.
        """

        return PartialBatchErrorException(
            'Some blobs failed',
            response=None,
            parts=[MagicMock(status_code=status_code) for status_code in status_codes],
        )


@mock_aws
class BulkDeleteFilesS3TestCase(SimpleTestCase):

    def setUp(self):
        boto3.client('s3', region_name='us-east-1').create_bucket(Bucket=BUCKET_NAME)
        self.storage = S3Boto3Storage(bucket_name=BUCKET_NAME, region_name='us-east-1')
        # The mock keeps the bucket and its files from one test to the next
        self.storage.bucket.objects.all().delete()

    def test_deletes_a_page_of_the_files_that_start_with_a_prefix(self):
        for key in ('a/x.xlsx', 'a/x_AbC1234.xlsx', 'a/xy.xlsx', 'b/x_AbC1234.xlsx'):
            self.storage.bucket.put_object(Key=key, Body=b'data')

        assert delete_files_page('a/x_', self.storage)
        assert not delete_files_page('a/x_', self.storage)

        keys = sorted(obj.key for obj in self.storage.bucket.objects.all())
        assert keys == ['a/x.xlsx', 'a/xy.xlsx', 'b/x_AbC1234.xlsx']

    def test_deletes_files_and_ignores_missing_keys(self):
        self.storage.bucket.put_object(Key='a/file.jpg', Body=b'data')
        self.storage.bucket.put_object(Key='a/other.jpg', Body=b'data')

        bulk_delete_files(['a/file.jpg', 'a/missing.jpg'], self.storage)

        keys = [obj.key for obj in self.storage.bucket.objects.all()]
        assert keys == ['a/other.jpg']

    def test_raises_when_s3_fails_to_delete_a_file(self):
        # The response is checked against the S3 service model, so it has the
        # shape that S3 sends when a key fails in a quiet `DeleteObjects`
        client = self.storage.bucket.meta.client
        with Stubber(client) as stubber:
            stubber.add_response(
                'delete_objects',
                {
                    'Errors': [
                        {
                            'Key': 'a/file.jpg',
                            'Code': 'AccessDenied',
                            'Message': 'Access Denied',
                        }
                    ]
                },
                {
                    'Bucket': BUCKET_NAME,
                    'Delete': {
                        'Objects': [{'Key': 'a/file.jpg'}, {'Key': 'a/other.jpg'}],
                        'Quiet': True,
                    },
                },
            )
            with pytest.raises(S3DeleteError) as exc_info:
                bulk_delete_files(['a/file.jpg', 'a/other.jpg'], self.storage)

        assert exc_info.value.errors[0]['Key'] == 'a/file.jpg'
        assert exc_info.value.paths == ['a/file.jpg']
        assert 'a/file.jpg (AccessDenied)' in str(exc_info.value)
