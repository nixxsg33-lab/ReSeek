"""Django storage that keeps uploaded photos in a private Vercel Blob store."""
import mimetypes
import uuid
from pathlib import PurePosixPath

from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.utils.deconstruct import deconstructible
from vercel.blob import sync as blob
from vercel.blob.errors import BlobNotFoundError


@deconstructible
class PrivateBlobStorage(Storage):
    def get_available_name(self, name, max_length=None):
        # A random name avoids clashes and hides the original file name.
        path = PurePosixPath(name.replace('\\', '/'))
        return f'{path.parent}/{uuid.uuid4().hex}{path.suffix.lower()}'

    def _save(self, name, content):
        content.seek(0)
        blob.put_blob(
            name,
            content.read(),
            access='private',
            content_type=mimetypes.guess_type(name)[0] or 'application/octet-stream',
        )
        return name

    def _open(self, name, mode='rb'):
        try:
            result = blob.get_blob(name, access='private')
        except BlobNotFoundError as error:
            raise FileNotFoundError(name) from error
        return ContentFile(result.body, name=name)

    def exists(self, name):
        try:
            blob.head_blob(name)
        except BlobNotFoundError:
            return False
        return True

    def size(self, name):
        return blob.head_blob(name).size

    def delete(self, name):
        if name:
            blob.delete_blob(name)

    def url(self, name):
        # Private files have no public address; views check the owner and stream them.
        return f'/media/{name}'
