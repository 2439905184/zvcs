from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class BlobLocation:
    blob_hash: str
    size: int
    pack_name: str
    entry_name: str
    compression: str = "deflated"


@dataclass(frozen=True)
class ManifestEntry:
    path: str
    blob_hash: str
    mode: int
    size: int
    mtime_ns: Optional[int] = None


@dataclass(frozen=True)
class CommitRecord:
    id: str
    parent_id: Optional[str]
    manifest_id: str
    author_name: str
    author_email: Optional[str]
    message: str
    created_at: str


@dataclass(frozen=True)
class RefRecord:
    name: str
    kind: str  # branch | tag
    commit_id: str
