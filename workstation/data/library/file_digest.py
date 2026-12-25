"""Stream verified assets without reopening a file between checking and use."""
import hashlib


def sha256(stream, digest=None):
    # DDS still runs on 3.10, before hashlib.file_digest.
    if digest is None:
        digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    return digest.hexdigest()
