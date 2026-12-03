"""Bind the policy fit's dealt decks to the candidate's pinned package."""
import hashlib
import re

_FIELD = "s201_fit_deals"


def fit_metadata(keys):
    ordered = sorted(set(keys))
    if not ordered or any(re.fullmatch(r"deck:[0-9a-f]{64}", key) is None for key in ordered):
        raise ValueError("expected nonempty canonical fit deal keys")
    digest = hashlib.sha256("".join(key + "\n" for key in ordered).encode("ascii")).hexdigest()
    return {_FIELD: {"keys": ordered, "sha256": digest}}


def read_fit_deals(metadata):
    manifest = metadata.get(_FIELD)
    if not isinstance(manifest, dict) or not isinstance(manifest.get("keys"), list):
        raise ValueError("missing policy fit deal manifest")
    keys = manifest["keys"]
    if any(not isinstance(key, str) for key in keys) or fit_metadata(keys)[_FIELD] != manifest:
        raise ValueError("invalid policy fit deal manifest")
    return frozenset(keys), manifest["sha256"]
