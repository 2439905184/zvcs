from __future__ import annotations

import hashlib
import os
import shutil
import zipfile
from pathlib import Path

from ..domain.models import BlobLocation
from ..utils.fs import ensure_dir


class BlobStore:
    def __init__(self, packs_dir: Path, max_pack_bytes: int = 64 * 1024 * 1024):
        self.packs_dir = packs_dir
        self.max_pack_bytes = max_pack_bytes
        ensure_dir(self.packs_dir)

    def _entry_name(self, blob_hash: str) -> str:
        return f"objects/{blob_hash[:2]}/{blob_hash[2:]}"

    def _pack_path(self, name: str) -> Path:
        return self.packs_dir / name

    def _list_packs(self) -> list[str]:
        names = [p.name for p in self.packs_dir.glob("pack-*.zip") if p.is_file()]
        names.sort()
        return names

    def _next_pack_name(self) -> str:
        names = self._list_packs()
        if not names:
            return "pack-000001.zip"
        last = names[-1]
        try:
            num = int(last.replace("pack-", "").replace(".zip", ""))
        except ValueError:
            num = len(names)
        return f"pack-{num + 1:06d}.zip"

    def _select_pack_for_write(self, incoming_size: int) -> str:
        names = self._list_packs()
        if not names:
            return self._next_pack_name()
        last = names[-1]
        last_path = self._pack_path(last)
        try:
            size = last_path.stat().st_size
        except FileNotFoundError:
            size = 0
        # If pack is already big, roll over (rough heuristic using incoming raw size).
        if size + incoming_size > self.max_pack_bytes and size > 0:
            return self._next_pack_name()
        return last

    def put(self, blob_hash: str, data: bytes) -> BlobLocation:
        pack_name = self._select_pack_for_write(len(data))
        pack_path = self._pack_path(pack_name)
        entry_name = self._entry_name(blob_hash)
        mode = "a" if pack_path.exists() else "w"
        with zipfile.ZipFile(pack_path, mode, compression=zipfile.ZIP_DEFLATED) as z:
            names = set(z.namelist())
            if entry_name not in names:
                z.writestr(entry_name, data)
        return BlobLocation(
            blob_hash=blob_hash,
            size=len(data),
            pack_name=pack_name,
            entry_name=entry_name,
            compression="deflated",
        )

    def put_from_file(self, blob_hash: str, src_path: Path, size: int) -> BlobLocation:
        """Store a blob from a file path without loading the whole file into memory."""
        pack_name = self._select_pack_for_write(size)
        pack_path = self._pack_path(pack_name)
        entry_name = self._entry_name(blob_hash)
        mode = "a" if pack_path.exists() else "w"
        with zipfile.ZipFile(pack_path, mode, compression=zipfile.ZIP_DEFLATED) as z:
            names = set(z.namelist())
            if entry_name not in names:
                with open(src_path, "rb") as src, z.open(entry_name, "w") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
        return BlobLocation(
            blob_hash=blob_hash,
            size=size,
            pack_name=pack_name,
            entry_name=entry_name,
            compression="deflated",
        )

    def get(self, location: BlobLocation) -> bytes:
        pack_path = self._pack_path(location.pack_name)
        with zipfile.ZipFile(pack_path, "r") as z:
            return z.read(location.entry_name)

    def hash_blob(self, location: BlobLocation) -> tuple[str, int]:
        """Stream-hash a stored blob without loading it fully into memory."""
        z, r = self.open_reader(location)
        try:
            h = hashlib.sha256()
            size = 0
            for chunk in iter(lambda: r.read(1024 * 1024), b""):
                h.update(chunk)
                size += len(chunk)
            return h.hexdigest(), size
        finally:
            r.close()
            z.close()

    def extract_to(self, location: BlobLocation, dest_path: Path) -> None:
        """Stream a blob from its pack to a destination file atomically."""
        pack_path = self._pack_path(location.pack_name)
        ensure_dir(dest_path.parent)
        tmp = dest_path.with_suffix(dest_path.suffix + ".tmp")
        try:
            with zipfile.ZipFile(pack_path, "r") as z, z.open(location.entry_name, "r") as src, open(tmp, "wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            os.replace(tmp, dest_path)
        except Exception:
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass
            raise

    def open_reader(self, location: BlobLocation):
        """Return (zipfile, reader) context-like pair; caller must close both via returned context manager."""
        pack_path = self._pack_path(location.pack_name)
        z = zipfile.ZipFile(pack_path, "r")
        try:
            r = z.open(location.entry_name, "r")
        except Exception:
            z.close()
            raise
        return z, r

    def exists_in_pack(self, location: BlobLocation) -> bool:
        pack_path = self._pack_path(location.pack_name)
        if not pack_path.exists():
            return False
        with zipfile.ZipFile(pack_path, "r") as z:
            return location.entry_name in set(z.namelist())
