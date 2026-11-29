"""The file contract shared by holdout preparation and replay."""

import hashlib
from pathlib import Path


SCHEMA = "shengji-s168-heldout-v1"


def verified_bytes(path, sha):
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError(f"SHA-256 mismatch for {path}")
    return raw
