from __future__ import annotations

import hashlib
import json
from typing import Iterable

from .models import ManifestEntry


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_stream(chunks) -> str:
    h = hashlib.sha256()
    for chunk in chunks:
        h.update(chunk)
    return h.hexdigest()


def hash_file(path) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def manifest_id_for_entries(entries: Iterable[ManifestEntry]) -> str:
    # Canonical manifest representation for stable hashing.
    items = [
        {
            "path": e.path,
            "blob_hash": e.blob_hash,
            "mode": e.mode,
            "size": e.size,
        }
        for e in sorted(entries, key=lambda x: x.path)
    ]
    payload = json.dumps(items, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return sha256_bytes(payload)


def commit_id_for(payload: dict) -> str:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return sha256_bytes(data)
