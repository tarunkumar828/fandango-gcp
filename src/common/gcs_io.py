import io
import os
from typing import Iterable, List
from google.cloud import storage

def _client():
    return storage.Client()

def read_text(bucket: str, blob_path: str, encoding: str = "utf-8") -> str:
    b = _client().bucket(bucket).blob(blob_path)
    return b.download_as_text(encoding=encoding)

def write_text(bucket: str, blob_path: str, text: str, content_type: str = "text/plain"):
    b = _client().bucket(bucket).blob(blob_path)
    b.upload_from_string(text, content_type=content_type)

def download_blob_to_file(bucket: str, blob_path: str, local_path: str):
    b = _client().bucket(bucket).blob(blob_path)
    os.makedirs(os.path.dirname(local_path), exist_ok=True)
    b.download_to_filename(local_path)

def upload_file(bucket: str, blob_path: str, local_path: str, content_type: str | None = None):
    b = _client().bucket(bucket).blob(blob_path)
    b.upload_from_filename(local_path, content_type=content_type)

def list_prefix(bucket: str, prefix: str) -> List[str]:
    return [b.name for b in _client().list_blobs(bucket, prefix=prefix)]

def stream_upload_lines(bucket: str, blob_path: str, lines: Iterable[str], newline: str = "\n"):
    buf = io.StringIO()
    for line in lines:
        buf.write(line.rstrip("\n") + newline)
    write_text(bucket, blob_path, buf.getvalue(), content_type="text/csv")
