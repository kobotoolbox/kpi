import os
import posixpath
import shutil
from typing import Iterable

from azure.storage.blob import PartialBatchErrorException
from django.conf import settings
from django.core.files.storage import FileSystemStorage, Storage
from rest_framework import status
from storages.backends.azure_storage import AzureStorage
from storages.backends.s3 import S3Storage

from kpi.exceptions import BulkDeleteError, S3DeleteError


def bulk_delete_files(
    file_paths: Iterable[str], storage: Storage, whole_folders: bool = True
) -> None:
    """
    Delete specific files from storage using backend-specific bulk APIs.

    Unlike a directory-based approach, this function takes exact file paths
    and deletes them directly without any listing step, which is much faster
    when the paths are already known.

    * FileSystemStorage – deletes the folder of each file, with everything in
      it. With `whole_folders=False`, deletes only the files, then each folder
      that they leave empty.
    * S3Storage         – deletes files in batches of 1 000 with delete_objects().
    * AzureStorage      – deletes files in batches of 256 with delete_blobs().

    Subclasses, e.g. the private storages, and storage proxies are recognized.

    ``file_paths`` must contain paths relative to the storage root.
    """
    if not file_paths:
        return

    if is_filesystem_storage(storage):
        if whole_folders:
            parent_dirs = {os.path.dirname(p) for p in file_paths if p}
            for directory in parent_dirs:
                rmdir(directory, storage)
        else:
            _delete_files_and_empty_folders(file_paths, storage)

    elif is_s3_storage(storage):
        _bulk_delete_files_s3(file_paths, storage)

    elif is_azure_storage(storage):
        _bulk_delete_files_azure(file_paths, storage)

    else:
        for path in file_paths:
            storage.delete(path)


def delete_files_page(prefix: str, storage: Storage) -> bool:
    """
    Delete the next page of the files whose path starts with `prefix`, and
    return whether any was found.

    * S3Storage         – lists, then deletes, up to `S3_DELETE_BATCH_SIZE` files.
    * AzureStorage      – lists, then deletes, up to `AZURE_DELETE_BATCH_SIZE`
      files.

    Other storages, e.g. FileSystemStorage, delete at once the files of the
    folder of `prefix` whose name starts with the rest of `prefix`, without
    the subfolders. Subclasses, e.g. the private storages, and storage proxies
    are recognized.

    ``prefix`` must be relative to the storage root.
    """

    prefix = prefix.lstrip('/')
    if not prefix:
        raise ValueError('`prefix` must not be empty')

    if is_s3_storage(storage) or is_azure_storage(storage):
        location = getattr(storage, 'location', '').strip('/')
        full_prefix = f'{location}/{prefix}' if location else prefix
        if is_s3_storage(storage):
            keys = [
                summary.key
                for summary in storage.bucket.objects.filter(Prefix=full_prefix).limit(
                    settings.S3_DELETE_BATCH_SIZE
                )
            ]
        else:
            pages = storage.client.list_blobs(
                name_starts_with=full_prefix,
                results_per_page=settings.AZURE_DELETE_BATCH_SIZE,
            ).by_page()
            keys = [blob.name for blob in next(pages, [])]

        if not keys:
            return False

        # `bulk_delete_files()` adds the location back
        bulk_delete_files(
            [key[len(location) + 1 :] if location else key for key in keys], storage
        )
        return True

    directory, name_prefix = posixpath.split(prefix)
    if is_filesystem_storage(storage) and not storage.exists(directory):
        return False

    _, files = storage.listdir(directory)
    paths = [
        posixpath.join(directory, name)
        for name in files
        if name.startswith(name_prefix)
    ]
    for path in paths:
        storage.delete(path)
    return bool(paths)


def delete_folder_page(directory: str, storage: Storage) -> bool:
    """
    Delete the next page of the files under `directory`, and return whether
    any was found.

    * FileSystemStorage – deletes the whole folder at once.
    * S3Storage         – lists, then deletes, up to `S3_DELETE_BATCH_SIZE` files.
    * AzureStorage      – lists, then deletes, up to `AZURE_DELETE_BATCH_SIZE`
      files.

    Other storages delete the whole folder at once, with `rmdir()`. Subclasses,
    e.g. the private storages, and storage proxies are recognized.

    ``directory`` must be relative to the storage root.
    """

    directory = directory.strip('/')
    if not directory:
        raise ValueError('`directory` must not be the storage root')

    if is_filesystem_storage(storage):
        if not storage.exists(directory):
            return False
        shutil.rmtree(storage.path(directory))
        return True

    if not (is_s3_storage(storage) or is_azure_storage(storage)):
        directories, files = storage.listdir(directory)
        rmdir(directory, storage)
        return bool(directories or files)

    # The trailing slash keeps out the folders whose name starts with the
    # name of `directory`
    return delete_files_page(f'{directory}/', storage)


def is_azure_storage(storage) -> bool:
    # Case 1: storage *is* an AzureStorage
    if isinstance(storage, AzureStorage):
        return True

    # Case 2: storage is a proxy exposing a backend
    backend = getattr(storage, 'backend', None)
    if backend is not None and isinstance(backend, AzureStorage):
        return True

    return False


def is_filesystem_storage(storage) -> bool:
    # Case 1: storage *is* a FileSystemStorage
    if isinstance(storage, FileSystemStorage):
        return True

    # Case 2: storage is a proxy exposing a backend
    backend = getattr(storage, 'backend', None)
    if backend is not None and isinstance(backend, FileSystemStorage):
        return True

    return False


def is_s3_storage(storage) -> bool:
    # Case 1: storage *is* a S3Storage
    if isinstance(storage, S3Storage):
        return True

    # Case 2: storage is a proxy exposing a backend
    backend = getattr(storage, 'backend', None)
    if backend is not None and isinstance(backend, S3Storage):
        return True

    return False


def rmdir(directory: str, storage: Storage):
    """
    Delete `directory` (and recursively all files and folders inside it).
    `directory` location must be relative to default storage.
    """
    def _recursive_delete(path):
        directories, files = storage.listdir(path)
        for file_ in files:
            storage.delete(os.path.join(path, file_))
        for directory_ in directories:
            _recursive_delete(os.path.join(path, directory_))

    if is_filesystem_storage(storage):
        if storage.exists(directory):
            shutil.rmtree(storage.path(directory))
    else:
        _recursive_delete(directory)


def _bulk_delete_files_s3(file_paths: Iterable[str], storage: S3Storage) -> None:
    """
    Delete S3 objects by exact key, with no listing step.

    Raise `S3DeleteError` when S3 fails to delete any of them. A missing key
    is not an error: S3 reports it as deleted.
    """

    bucket = storage.bucket
    location = getattr(storage, 'location', '').strip('/')
    pending: list[dict] = []
    path_by_key: dict[str, str] = {}

    def _flush(keys: list[dict]) -> None:
        # `delete_objects()` raises nothing when some keys fail: it lists them
        # in `Errors`, which `Quiet` keeps as the only content of the response
        response = bucket.delete_objects(Delete={'Objects': keys, 'Quiet': True})
        if errors := response.get('Errors'):
            raise S3DeleteError(
                errors, [path_by_key.get(error.get('Key')) for error in errors]
            )

    for path in file_paths:
        key = path.strip('/')
        key = f'{location}/{key}' if location else key
        path_by_key[key] = path
        pending.append({'Key': key})
        if len(pending) == settings.S3_DELETE_BATCH_SIZE:
            _flush(pending)
            pending = []

    if pending:
        _flush(pending)


def _bulk_delete_files_azure(file_paths: Iterable[str], storage: AzureStorage):
    """
    Delete Azure blobs by exact name, with no listing step.

    Raise `BulkDeleteError` when Azure fails to delete any of them. A missing
    blob is not an error.
    """
    container_client = storage.client
    location = getattr(storage, 'location', '').strip('/')
    pending: list[str] = []
    path_by_name: dict[str, str] = {}

    def _flush(names: list[str]):
        try:
            container_client.delete_blobs(*names)
        except PartialBatchErrorException as e:
            # One part per blob, in the order of `names`. 200 and 202 are
            # successes, 404 a blob that is already gone
            status_code_by_name = {
                name: part.status_code
                for name, part in zip(names, e.parts)
                if part.status_code
                not in (
                    status.HTTP_200_OK,
                    status.HTTP_202_ACCEPTED,
                    status.HTTP_404_NOT_FOUND,
                )
            }
            if status_code_by_name:
                shown = ', '.join(
                    f'{name} ({status_code})'
                    for name, status_code in list(status_code_by_name.items())[:5]
                )
                raise BulkDeleteError(
                    f'Azure failed to delete {len(status_code_by_name)} blobs: '
                    f'{shown}',
                    [path_by_name[name] for name in status_code_by_name],
                ) from e

    for path in file_paths:
        name = path.strip('/')
        name = f'{location}/{name}' if location else name
        path_by_name[name] = path
        pending.append(name)
        if len(pending) == settings.AZURE_DELETE_BATCH_SIZE:
            _flush(pending)
            pending = []

    if pending:
        _flush(pending)


def _delete_files_and_empty_folders(
    file_paths: Iterable[str], storage: FileSystemStorage
) -> None:
    """
    Delete each file of `file_paths`, then each of their folders that is left
    empty. Missing files and folders are ignored.
    """

    parent_dirs = set()
    for path in file_paths:
        if path:
            storage.delete(path)
            parent_dirs.add(os.path.dirname(path))

    for directory in parent_dirs:
        try:
            # Removes the folder only if it is empty, so that a file written
            # meanwhile is never lost
            os.rmdir(storage.path(directory))
        except OSError:
            pass
