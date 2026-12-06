"""Canonical JSON fingerprints for reproducible experiment artifacts."""
import hashlib
import json

def fingerprint(value) -> str:
    payload = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
