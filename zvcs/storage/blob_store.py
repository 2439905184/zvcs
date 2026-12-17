from __future__ import annotations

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

    def get(self, location: BlobLocation) -> bytes:
        pack_path = self._pack_path(location.pack_name)
        with zipfile.ZipFile(pack_path, "r") as z:
            return z.read(location.entry_name)

    def exists_in_pack(self, location: BlobLocation) -> bool:
        pack_path = self._pack_path(location.pack_name)
        if not pack_path.exists():
            return False
        with zipfile.ZipFile(pack_path, "r") as z:
            return location.entry_name in set(z.namelist())
