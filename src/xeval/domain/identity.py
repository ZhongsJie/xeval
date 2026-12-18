"""Compute stable public content identities."""

import hashlib
import json


def content_fingerprint(value: object) -> str:
    """Hash stable public JSON content independently of whitespace and key order."""
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
