from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..utils.fs import atomic_write_text


class IndexStore:
    def __init__(self, index_path: Path):
        self.index_path = index_path

    def load(self) -> dict[str, dict[str, Any]]:
        if not self.index_path.exists():
            return {"version": 1, "entries": {}}
        data = json.loads(self.index_path.read_text(encoding="utf-8"))
        if "entries" not in data:
            data["entries"] = {}
        if "version" not in data:
            data["version"] = 1
        return data

    def save(self, data: dict[str, dict[str, Any]]) -> None:
        atomic_write_text(self.index_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    def get_entries(self) -> dict[str, dict[str, Any]]:
        return self.load().get("entries", {})

    def set_entries(self, entries: dict[str, dict[str, Any]]) -> None:
        self.save({"version": 1, "entries": entries})

    def upsert(self, path: str, entry: dict[str, Any]) -> None:
        data = self.load()
        data.setdefault("entries", {})[path] = entry
        self.save(data)

    def remove(self, path: str) -> None:
        data = self.load()
        entries = data.setdefault("entries", {})
        if path in entries:
            del entries[path]
            self.save(data)

    def clear(self) -> None:
        self.set_entries({})
