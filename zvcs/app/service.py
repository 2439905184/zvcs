from __future__ import annotations

import difflib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..domain.errors import (
    DirtyWorkspaceError,
    NothingToCommitError,
    RefNotFoundError,
    RepoAlreadyExistsError,
    RepoNotFoundError,
)
from ..domain.hash import commit_id_for, hash_file, manifest_id_for_entries
from ..domain.ignore import IgnoreMatcher
from ..domain.models import CommitRecord, ManifestEntry, RefRecord
from ..storage.blob_store import BlobStore
from ..storage.db import RepoDB
from ..storage.index_store import IndexStore
from ..storage.refs import branch_ref, get_head_commit_id, resolve_commit_ref, tag_ref
from ..storage.repo import Repository, utc_now_iso
from ..storage.workspace import file_mode, iter_workspace_files
from ..utils.fs import atomic_write_bytes, ensure_dir, normalize_relpath


@dataclass
class StatusResult:
    branch: Optional[str]
    detached: bool
    staged: list[str]
    modified: list[str]
    deleted: list[str]
    untracked: list[str]


class ZVCS:
    def __init__(self, root: Path, require_repo: bool = True):
        self.repo = Repository(root.resolve())
        if require_repo and not self.repo.exists():
            raise RepoNotFoundError("Not a zvcs repository (or any parent): .zvcs not found")
        self.db: Optional[RepoDB] = None
        self.blobs = BlobStore(self.repo.paths.packs_dir)
        self.index = IndexStore(self.repo.paths.index_path)
        if self.repo.exists():
            self.db = RepoDB(self.repo.paths.db_path)

    @classmethod
    def open(cls, start: Path) -> "ZVCS":
        repo = Repository.discover(start)
        return cls(repo.paths.root, require_repo=True)

    @classmethod
    def create_for_init(cls, root: Path) -> "ZVCS":
        return cls(root, require_repo=False)

    def close(self) -> None:
        if self.db is not None:
            self.db.close()
            self.db = None

    def __enter__(self) -> "ZVCS":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _db(self) -> RepoDB:
        if self.db is None:
            self.db = RepoDB(self.repo.paths.db_path)
        return self.db

    # ---------- init ----------
    def init(self, default_branch: str = "main") -> None:
        if self.repo.paths.db_path.exists():
            raise RepoAlreadyExistsError(f"Repository already exists: {self.repo.paths.zvcs_dir}")
        self.repo.ensure_layout()
        db = self._db()
        db.init_schema()
        db.begin()
        try:
            db.set_meta("version", "1")
            db.set_meta("created_at", utc_now_iso())
            db.set_meta("default_branch", default_branch)
            db.commit_tx()
        except Exception:
            db.rollback()
            raise
        self.repo.write_head_ref(branch_ref(default_branch))
        self.index.save({"version": 1, "entries": {}})

    # ---------- helpers ----------
    def _ignore(self) -> IgnoreMatcher:
        return IgnoreMatcher.from_file(self.repo.paths.ignore_path)

    def _head_commit(self) -> Optional[CommitRecord]:
        commit_id = get_head_commit_id(self.repo, self._db())
        if not commit_id:
            return None
        return self._db().get_commit(commit_id)

    def _head_manifest_map(self) -> dict[str, ManifestEntry]:
        commit = self._head_commit()
        if not commit:
            return {}
        entries = self._db().get_manifest_entries(commit.manifest_id)
        return {e.path: e for e in entries}

    def _index_map(self) -> dict[str, dict]:
        return self.index.get_entries()

    def _resolve_target_commit(self, name: str) -> CommitRecord:
        commit_id = resolve_commit_ref(self.repo, self._db(), name)
        commit = self._db().get_commit(commit_id)
        if not commit:
            raise RefNotFoundError(f"Commit not found: {name}")
        return commit

    # ---------- add ----------
    def add(self, paths: list[str]) -> list[str]:
        ignore = self._ignore()
        index_entries = self._index_map()
        files: list[Path] = []

        for raw in paths:
            p = (self.repo.paths.root / raw).resolve()
            if not p.exists():
                raise FileNotFoundError(raw)
            if p.is_dir():
                for fp in self._walk_dir(p, ignore):
                    files.append(fp)
            else:
                rel = self.repo.relpath(p)
                if ignore.is_ignored(rel, is_dir=False):
                    continue
                if rel == ".zvcs" or rel.startswith(".zvcs/"):
                    continue
                files.append(p)

        seen: set[str] = set()
        uniq_files: list[Path] = []
        for f in files:
            rp = self.repo.relpath(f)
            if rp in seen:
                continue
            seen.add(rp)
            uniq_files.append(f)

        staged: list[str] = []
        db = self._db()
        db.begin()
        try:
            for f in uniq_files:
                rel = self.repo.relpath(f)
                blob_hash, size = hash_file(f)
                if not db.has_blob(blob_hash):
                    loc = self.blobs.put_from_file(blob_hash, f, size)
                    db.put_blob(loc, utc_now_iso())
                st = f.stat()
                index_entries[rel] = {
                    "blob_hash": blob_hash,
                    "mode": file_mode(f),
                    "size": size,
                    "mtime_ns": st.st_mtime_ns,
                }
                staged.append(rel)
            db.commit_tx()
        except Exception:
            db.rollback()
            raise

        self.index.set_entries(dict(sorted(index_entries.items())))
        return sorted(staged)

    def _walk_dir(self, dir_path: Path, ignore: IgnoreMatcher) -> list[Path]:
        out: list[Path] = []
        stack = [dir_path]
        while stack:
            cur = stack.pop()
            children = sorted(cur.iterdir(), key=lambda x: x.name)
            for child in children:
                rel = self.repo.relpath(child)
                if child.is_dir():
                    if ignore.is_ignored(rel, is_dir=True):
                        continue
                    stack.append(child)
                else:
                    if ignore.is_ignored(rel, is_dir=False):
                        continue
                    if rel == ".zvcs" or rel.startswith(".zvcs/"):
                        continue
                    out.append(child)
        return out

    # ---------- commit ----------
    def commit(self, message: str, author_name: Optional[str] = None, author_email: Optional[str] = None) -> CommitRecord:
        index_entries = self._index_map()
        if not index_entries:
            raise NothingToCommitError("Nothing to commit (index is empty). Use 'zvcs add <path>' first.")

        name = author_name
        email = author_email
        if not name:
            name, default_email = self.repo.default_user()
            if email is None:
                email = default_email

        db = self._db()
        parent_id = get_head_commit_id(self.repo, db)
        entries = [
            ManifestEntry(
                path=normalize_relpath(path),
                blob_hash=meta["blob_hash"],
                mode=int(meta.get("mode", 0o100644)),
                size=int(meta["size"]),
                mtime_ns=meta.get("mtime_ns"),
            )
            for path, meta in index_entries.items()
        ]
        entries.sort(key=lambda e: e.path)
        manifest_id = manifest_id_for_entries(entries)
        created_at = utc_now_iso()
        commit_payload = {
            "parent_id": parent_id,
            "manifest_id": manifest_id,
            "author_name": name,
            "author_email": email,
            "message": message,
            "created_at": created_at,
        }
        cid = commit_id_for(commit_payload)
        record = CommitRecord(
            id=cid,
            parent_id=parent_id,
            manifest_id=manifest_id,
            author_name=name,
            author_email=email,
            message=message,
            created_at=created_at,
        )

        head = self.repo.read_head()
        db.begin()
        try:
            db.put_manifest_entries(manifest_id, entries)
            db.put_commit(record)
            if head.startswith("ref:"):
                ref_name = head.split(":", 1)[1].strip()
                kind = "branch" if ref_name.startswith("refs/heads/") else "ref"
                db.upsert_ref(RefRecord(name=ref_name, kind=kind, commit_id=cid))
            db.commit_tx()
        except Exception:
            db.rollback()
            raise

        if not head.startswith("ref:"):
            self.repo.write_head_detached(cid)

        # Keep index as the committed snapshot (full next-tree model).
        # This allows incremental adds across commits.
        return record

    # ---------- status ----------
    def status(self) -> StatusResult:
        ignore = self._ignore()
        head_map = self._head_manifest_map()
        index_map = self._index_map()

        staged: list[str] = []
        for path, ie in index_map.items():
            he = head_map.get(path)
            if he is None or he.blob_hash != ie["blob_hash"] or int(he.mode) != int(ie.get("mode", 0o100644)):
                staged.append(path)

        workspace_files: dict[str, tuple[Path, object]] = {}
        for p in iter_workspace_files(self.repo.paths.root, ignore):
            rel = self.repo.relpath(p)
            workspace_files[rel] = (p, p.stat())

        modified: list[str] = []
        deleted: list[str] = []
        untracked: list[str] = []
        tracked_paths = set(head_map.keys()) | set(index_map.keys())

        for path in sorted(tracked_paths):
            if path not in workspace_files:
                deleted.append(path)
                continue
            p, st = workspace_files[path]
            if path in index_map:
                ie = index_map[path]
                same_fast = int(ie.get("size", -1)) == st.st_size and int(ie.get("mtime_ns", -2)) == st.st_mtime_ns
                if same_fast:
                    continue
                cur_hash, _ = hash_file(p)
                if cur_hash != ie["blob_hash"]:
                    modified.append(path)
            else:
                he = head_map[path]
                same_fast = (he.size == st.st_size and he.mtime_ns is not None and int(he.mtime_ns) == st.st_mtime_ns)
                if same_fast:
                    continue
                cur_hash, _ = hash_file(p)
                if cur_hash != he.blob_hash:
                    modified.append(path)

        for path in sorted(workspace_files.keys()):
            if path not in tracked_paths:
                untracked.append(path)

        head = self.repo.read_head()
        detached = not head.startswith("ref:")
        branch = None
        if not detached:
            ref_name = head.split(":", 1)[1].strip()
            branch = ref_name[len("refs/heads/"):] if ref_name.startswith("refs/heads/") else ref_name

        return StatusResult(
            branch=branch,
            detached=detached,
            staged=sorted(set(staged)),
            modified=sorted(set(modified)),
            deleted=sorted(set(deleted)),
            untracked=sorted(set(untracked)),
        )

    # ---------- log ----------
    def log(self, limit: int = 20, ref: Optional[str] = None) -> list[CommitRecord]:
        db = self._db()
        if ref:
            commit = self._resolve_target_commit(ref)
            start = commit.id
        else:
            start = get_head_commit_id(self.repo, db)
        if not start:
            return []
        return db.list_commits_from(start, limit=limit)

    # ---------- diff ----------
    def diff_working_vs_index(self, path_filter: Optional[str] = None) -> str:
        # Baseline: HEAD overlaid by index entries (index represents staged intent).
        baseline: dict[str, dict] = {k: {"blob_hash": v.blob_hash, "size": v.size, "mode": v.mode} for k, v in self._head_manifest_map().items()}
        baseline.update(self._index_map())
        return self._diff_maps(baseline, self._workspace_map(), "index/HEAD", "workspace", path_filter)

    def diff_index_vs_head(self, path_filter: Optional[str] = None) -> str:
        head_map = {k: {"blob_hash": v.blob_hash, "size": v.size, "mode": v.mode} for k, v in self._head_manifest_map().items()}
        index_map = self._index_map()
        return self._diff_maps(head_map, index_map, "HEAD", "index", path_filter)

    def _workspace_map(self) -> dict[str, dict]:
        out = {}
        ignore = self._ignore()
        for p in iter_workspace_files(self.repo.paths.root, ignore):
            rel = self.repo.relpath(p)
            try:
                size = p.stat().st_size
            except OSError:
                size = None
            out[rel] = {"__workspace_path__": str(p), "size": size}
        return out

    def _read_head_bytes(self, entry: dict, limit: int = 8192) -> bytes:
        """Read a small prefix for binary detection without loading the whole blob."""
        if "__workspace_path__" in entry:
            with open(entry["__workspace_path__"], "rb") as f:
                return f.read(limit)
        loc = self._db().get_blob(entry["blob_hash"])
        if not loc:
            return b""
        z, r = self.blobs.open_reader(loc)
        try:
            return r.read(limit)
        finally:
            r.close()
            z.close()

    def _is_binary_entry(self, entry: dict) -> bool:
        head = self._read_head_bytes(entry)
        return b"\x00" in head

    def _load_text_for_map_entry(self, entry: dict) -> tuple[str, bool]:
        if "__workspace_path__" in entry:
            data = Path(entry["__workspace_path__"]).read_bytes()
        else:
            loc = self._db().get_blob(entry["blob_hash"])
            if not loc:
                return ("", True)
            data = self.blobs.get(loc)
        if b"\x00" in data[:8192]:
            return ("", True)
        return (data.decode("utf-8", errors="replace"), False)

    def _diff_maps(self, a: dict[str, dict], b: dict[str, dict], a_name: str, b_name: str, path_filter: Optional[str]) -> str:
        paths = sorted(set(a.keys()) | set(b.keys()))
        if path_filter:
            pf = normalize_relpath(path_filter)
            paths = [p for p in paths if p == pf or p.startswith(pf + "/")]
        chunks: list[str] = []
        for p in paths:
            ea = a.get(p)
            eb = b.get(p)
            if ea and eb:
                a_hash = ea.get("blob_hash")
                b_hash = eb.get("blob_hash")
                if a_hash and b_hash and a_hash == b_hash:
                    continue
                # Workspace-side entries may not carry a hash; compute lazily (streaming).
                if a_hash and not b_hash and "__workspace_path__" in eb:
                    a_size = ea.get("size")
                    b_size = eb.get("size")
                    if a_size is None or b_size is None or a_size == b_size:
                        bh, bsz = hash_file(Path(eb["__workspace_path__"]))
                        eb = {**eb, "blob_hash": bh, "size": bsz}
                        if bh == a_hash:
                            continue
                elif b_hash and not a_hash and "__workspace_path__" in ea:
                    a_size = ea.get("size")
                    b_size = eb.get("size")
                    if a_size is None or b_size is None or a_size == b_size:
                        ah, asz = hash_file(Path(ea["__workspace_path__"]))
                        ea = {**ea, "blob_hash": ah, "size": asz}
                        if ah == b_hash:
                            continue

            # Detect binary before loading full content to avoid large memory use.
            bina = self._is_binary_entry(ea) if ea else False
            binb = self._is_binary_entry(eb) if eb else False
            if bina or binb:
                a_hash = (ea or {}).get("blob_hash")
                b_hash = (eb or {}).get("blob_hash")
                a_size = (ea or {}).get("size")
                b_size = (eb or {}).get("size")
                if "__workspace_path__" in (ea or {}):
                    wp = Path(ea["__workspace_path__"])
                    try:
                        a_size = wp.stat().st_size
                    except Exception:
                        pass
                    if not a_hash:
                        ah, asz = hash_file(wp)
                        a_hash, a_size = ah, asz
                if "__workspace_path__" in (eb or {}):
                    wp = Path(eb["__workspace_path__"])
                    try:
                        b_size = wp.stat().st_size
                    except Exception:
                        pass
                    if not b_hash:
                        bh, bsz = hash_file(wp)
                        b_hash, b_size = bh, bsz
                chunks.append(f"Binary files differ: {p}")
                chunks.append(f"  {a_name}: {a_hash or '-'} ({a_size} bytes)")
                chunks.append(f"  {b_name}: {b_hash or '-'} ({b_size} bytes)")
                continue

            ta, _ = self._load_text_for_map_entry(ea) if ea else ("", False)
            tb, _ = self._load_text_for_map_entry(eb) if eb else ("", False)
            if ea and eb and ta == tb:
                continue
            diff = difflib.unified_diff(
                ta.splitlines(keepends=True),
                tb.splitlines(keepends=True),
                fromfile=f"{a_name}/{p}",
                tofile=f"{b_name}/{p}",
            )
            text = "".join(diff)
            if text:
                chunks.append(text.rstrip("\n"))
        return "\n".join(chunks)

    # ---------- branch/tag ----------
    def list_branches(self) -> list[tuple[str, bool]]:
        head = self.repo.read_head()
        cur = head.split(":", 1)[1].strip() if head.startswith("ref:") else None
        out = []
        for ref in self._db().list_refs("branch"):
            name = ref.name[len("refs/heads/"):] if ref.name.startswith("refs/heads/") else ref.name
            out.append((name, ref.name == cur))
        return out

    def create_branch(self, name: str, start_ref: Optional[str] = None) -> RefRecord:
        if not name:
            raise ValueError("Branch name is required")
        db = self._db()
        commit_id = resolve_commit_ref(self.repo, db, start_ref) if start_ref else get_head_commit_id(self.repo, db)
        if not commit_id:
            raise RefNotFoundError("No commits yet; cannot create branch")
        ref = RefRecord(name=branch_ref(name), kind="branch", commit_id=commit_id)
        db.begin()
        try:
            db.upsert_ref(ref)
            db.commit_tx()
        except Exception:
            db.rollback()
            raise
        return ref

    def create_tag(self, name: str, target_ref: Optional[str] = None) -> RefRecord:
        db = self._db()
        commit_id = resolve_commit_ref(self.repo, db, target_ref) if target_ref else get_head_commit_id(self.repo, db)
        if not commit_id:
            raise RefNotFoundError("No commits yet; cannot create tag")
        ref = RefRecord(name=tag_ref(name), kind="tag", commit_id=commit_id)
        db.begin()
        try:
            db.upsert_ref(ref)
            db.commit_tx()
        except Exception:
            db.rollback()
            raise
        return ref

    def list_tags(self) -> list[str]:
        out = []
        for ref in self._db().list_refs("tag"):
            out.append(ref.name[len("refs/tags/"):] if ref.name.startswith("refs/tags/") else ref.name)
        return out

    # ---------- checkout ----------
    def checkout(self, target: str, force: bool = False) -> str:
        db = self._db()
        target_branch_ref = None
        ref = db.get_ref(branch_ref(target))
        if ref:
            target_branch_ref = ref.name
            commit_id = ref.commit_id
        else:
            commit_id = resolve_commit_ref(self.repo, db, target)

        commit = db.get_commit(commit_id)
        if not commit:
            raise RefNotFoundError(f"Target commit not found: {target}")

        if not force:
            st = self.status()
            if st.staged or st.modified or st.deleted:
                raise DirtyWorkspaceError("Workspace has uncommitted changes. Commit/stash them first or use --force.")

        target_entries = db.get_manifest_entries(commit.manifest_id)
        target_map = {e.path: e for e in target_entries}
        current_map = self._head_manifest_map()

        for path in current_map.keys():
            if path not in target_map:
                abs_path = self.repo.paths.root / path
                if abs_path.exists():
                    abs_path.unlink()
                    self._cleanup_empty_dirs(abs_path.parent)

        for path, entry in target_map.items():
            loc = db.get_blob(entry.blob_hash)
            if not loc:
                raise RefNotFoundError(f"Missing blob object for {path}: {entry.blob_hash}")
            abs_path = self.repo.paths.root / path
            self.blobs.extract_to(loc, abs_path)
            actual_hash, actual_size = hash_file(abs_path)
            if actual_hash != entry.blob_hash or actual_size != entry.size:
                # Avoid leaving a corrupted file in place.
                try:
                    abs_path.unlink()
                except Exception:
                    pass
                raise ValueError(f"Blob hash mismatch for {path}")
            try:
                if os.name != "nt":
                    abs_path.chmod(entry.mode)
            except Exception:
                pass

        if target_branch_ref:
            self.repo.write_head_ref(target_branch_ref)
        else:
            self.repo.write_head_detached(commit_id)

        # Rebuild index to match checked-out snapshot for simplicity.
        new_index = {}
        for path, entry in target_map.items():
            abs_path = self.repo.paths.root / path
            mtime_ns = abs_path.stat().st_mtime_ns if abs_path.exists() else None
            new_index[path] = {
                "blob_hash": entry.blob_hash,
                "mode": entry.mode,
                "size": entry.size,
                "mtime_ns": mtime_ns,
            }
        self.index.set_entries(dict(sorted(new_index.items())))
        return commit_id

    def _cleanup_empty_dirs(self, start: Path) -> None:
        root = self.repo.paths.root.resolve()
        cur = start.resolve()
        while cur != root and cur.exists():
            try:
                cur.rmdir()
            except OSError:
                break
            cur = cur.parent

    # ---------- verify ----------
    def verify(self) -> list[str]:
        errors: list[str] = []
        db = self._db()
        blobs = db.list_blobs()
        for b in blobs:
            try:
                if not self.blobs.exists_in_pack(b):
                    errors.append(f"missing blob in pack: {b.blob_hash} ({b.pack_name}:{b.entry_name})")
                    continue
                actual_hash, actual_size = self.blobs.hash_blob(b)
                if actual_hash != b.blob_hash:
                    errors.append(f"hash mismatch: {b.blob_hash} != {actual_hash}")
                if actual_size != b.size:
                    errors.append(f"size mismatch: {b.blob_hash} expected {b.size} got {actual_size}")
            except Exception as e:
                errors.append(f"error reading {b.blob_hash}: {e}")

        rows = db.conn.execute("SELECT DISTINCT blob_hash FROM manifest_entries").fetchall()
        for r in rows:
            bh = r["blob_hash"]
            if not db.has_blob(bh):
                errors.append(f"manifest references missing blob record: {bh}")
        return errors
