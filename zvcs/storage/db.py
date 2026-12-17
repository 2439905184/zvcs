from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterable, Optional

from ..domain.models import BlobLocation, CommitRecord, ManifestEntry, RefRecord


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS commits (
  id TEXT PRIMARY KEY,
  parent_id TEXT,
  manifest_id TEXT NOT NULL,
  author_name TEXT NOT NULL,
  author_email TEXT,
  message TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS manifest_entries (
  manifest_id TEXT NOT NULL,
  path TEXT NOT NULL,
  blob_hash TEXT NOT NULL,
  mode INTEGER NOT NULL,
  size INTEGER NOT NULL,
  mtime_ns INTEGER,
  PRIMARY KEY (manifest_id, path)
);

CREATE TABLE IF NOT EXISTS blobs (
  blob_hash TEXT PRIMARY KEY,
  size INTEGER NOT NULL,
  compression TEXT NOT NULL,
  pack_name TEXT NOT NULL,
  entry_name TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS refs (
  name TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  commit_id TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_manifest_path ON manifest_entries(path);
CREATE INDEX IF NOT EXISTS idx_commits_parent ON commits(parent_id);
"""


class RepoDB:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "RepoDB":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc:
            try:
                self.conn.rollback()
            except Exception:
                pass
        self.close()

    def init_schema(self) -> None:
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def begin(self) -> None:
        self.conn.execute("BEGIN")

    def commit_tx(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()

    # meta
    def get_meta(self, key: str) -> Optional[str]:
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    # blobs
    def has_blob(self, blob_hash: str) -> bool:
        row = self.conn.execute("SELECT 1 FROM blobs WHERE blob_hash=?", (blob_hash,)).fetchone()
        return row is not None

    def put_blob(self, blob: BlobLocation, created_at: str) -> None:
        self.conn.execute(
            """
            INSERT OR IGNORE INTO blobs(blob_hash, size, compression, pack_name, entry_name, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (blob.blob_hash, blob.size, blob.compression, blob.pack_name, blob.entry_name, created_at),
        )

    def get_blob(self, blob_hash: str) -> Optional[BlobLocation]:
        row = self.conn.execute(
            "SELECT blob_hash, size, compression, pack_name, entry_name FROM blobs WHERE blob_hash=?",
            (blob_hash,),
        ).fetchone()
        if not row:
            return None
        return BlobLocation(
            blob_hash=row["blob_hash"],
            size=row["size"],
            compression=row["compression"],
            pack_name=row["pack_name"],
            entry_name=row["entry_name"],
        )

    def list_blobs(self) -> list[BlobLocation]:
        rows = self.conn.execute(
            "SELECT blob_hash, size, compression, pack_name, entry_name FROM blobs ORDER BY blob_hash"
        ).fetchall()
        return [
            BlobLocation(
                blob_hash=r["blob_hash"],
                size=r["size"],
                compression=r["compression"],
                pack_name=r["pack_name"],
                entry_name=r["entry_name"],
            )
            for r in rows
        ]

    # manifests
    def put_manifest_entries(self, manifest_id: str, entries: Iterable[ManifestEntry]) -> None:
        self.conn.executemany(
            """
            INSERT OR REPLACE INTO manifest_entries(manifest_id, path, blob_hash, mode, size, mtime_ns)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            [
                (manifest_id, e.path, e.blob_hash, e.mode, e.size, e.mtime_ns)
                for e in entries
            ],
        )

    def get_manifest_entries(self, manifest_id: str) -> list[ManifestEntry]:
        rows = self.conn.execute(
            """
            SELECT path, blob_hash, mode, size, mtime_ns
            FROM manifest_entries
            WHERE manifest_id=?
            ORDER BY path
            """,
            (manifest_id,),
        ).fetchall()
        return [
            ManifestEntry(
                path=r["path"],
                blob_hash=r["blob_hash"],
                mode=r["mode"],
                size=r["size"],
                mtime_ns=r["mtime_ns"],
            )
            for r in rows
        ]

    # commits
    def put_commit(self, commit: CommitRecord) -> None:
        self.conn.execute(
            """
            INSERT INTO commits(id, parent_id, manifest_id, author_name, author_email, message, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?)
            """,
            (
                commit.id,
                commit.parent_id,
                commit.manifest_id,
                commit.author_name,
                commit.author_email,
                commit.message,
                commit.created_at,
            ),
        )

    def get_commit(self, commit_id: str) -> Optional[CommitRecord]:
        row = self.conn.execute("SELECT * FROM commits WHERE id=?", (commit_id,)).fetchone()
        if not row:
            return None
        return CommitRecord(
            id=row["id"],
            parent_id=row["parent_id"],
            manifest_id=row["manifest_id"],
            author_name=row["author_name"],
            author_email=row["author_email"],
            message=row["message"],
            created_at=row["created_at"],
        )

    def list_commits_from(self, start_commit_id: str, limit: int = 50) -> list[CommitRecord]:
        commits: list[CommitRecord] = []
        cur = start_commit_id
        seen = set()
        while cur and len(commits) < limit and cur not in seen:
            seen.add(cur)
            c = self.get_commit(cur)
            if not c:
                break
            commits.append(c)
            cur = c.parent_id
        return commits

    # refs
    def upsert_ref(self, ref: RefRecord) -> None:
        self.conn.execute(
            "INSERT INTO refs(name, kind, commit_id) VALUES(?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET kind=excluded.kind, commit_id=excluded.commit_id",
            (ref.name, ref.kind, ref.commit_id),
        )

    def get_ref(self, name: str) -> Optional[RefRecord]:
        row = self.conn.execute("SELECT name, kind, commit_id FROM refs WHERE name=?", (name,)).fetchone()
        if not row:
            return None
        return RefRecord(name=row["name"], kind=row["kind"], commit_id=row["commit_id"])

    def list_refs(self, kind: Optional[str] = None) -> list[RefRecord]:
        if kind:
            rows = self.conn.execute(
                "SELECT name, kind, commit_id FROM refs WHERE kind=? ORDER BY name", (kind,)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT name, kind, commit_id FROM refs ORDER BY name").fetchall()
        return [RefRecord(name=r["name"], kind=r["kind"], commit_id=r["commit_id"]) for r in rows]

    def delete_ref(self, name: str) -> None:
        self.conn.execute("DELETE FROM refs WHERE name=?", (name,))
