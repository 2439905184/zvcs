from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from ..domain.errors import RepoNotFoundError
from ..utils.fs import atomic_write_text, ensure_dir, normalize_relpath


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass
class RepoPaths:
    root: Path
    zvcs_dir: Path
    db_path: Path
    objects_dir: Path
    packs_dir: Path
    index_path: Path
    head_path: Path
    config_path: Path
    ignore_path: Path


class Repository:
    def __init__(self, root: Path):
        self.paths = RepoPaths(
            root=root,
            zvcs_dir=root / ".zvcs",
            db_path=root / ".zvcs" / "repo.db",
            objects_dir=root / ".zvcs" / "objects",
            packs_dir=root / ".zvcs" / "objects" / "packs",
            index_path=root / ".zvcs" / "index.json",
            head_path=root / ".zvcs" / "HEAD",
            config_path=root / ".zvcs" / "config.toml",
            ignore_path=root / ".zvcsignore",
        )

    @staticmethod
    def discover(start: Path) -> "Repository":
        cur = start.resolve()
        for p in [cur, *cur.parents]:
            if (p / ".zvcs" / "repo.db").exists():
                return Repository(p)
        raise RepoNotFoundError("Not a zvcs repository (or any parent): .zvcs not found")

    def exists(self) -> bool:
        return self.paths.db_path.exists()

    def ensure_layout(self) -> None:
        ensure_dir(self.paths.zvcs_dir)
        ensure_dir(self.paths.objects_dir)
        ensure_dir(self.paths.packs_dir)
        if not self.paths.index_path.exists():
            atomic_write_text(self.paths.index_path, '{\n  "version": 1,\n  "entries": {}\n}\n')
        if not self.paths.head_path.exists():
            atomic_write_text(self.paths.head_path, "ref: refs/heads/main\n")
        if not self.paths.config_path.exists():
            atomic_write_text(self.paths.config_path, "version = 1\n")

    def relpath(self, path: Path) -> str:
        rel = path.resolve().relative_to(self.paths.root.resolve())
        return normalize_relpath(rel.as_posix())

    def read_head(self) -> str:
        return self.paths.head_path.read_text(encoding="utf-8").strip()

    def write_head_ref(self, ref_name: str) -> None:
        atomic_write_text(self.paths.head_path, f"ref: {ref_name}\n")

    def write_head_detached(self, commit_id: str) -> None:
        atomic_write_text(self.paths.head_path, f"{commit_id}\n")

    def is_head_detached(self) -> bool:
        return not self.read_head().startswith("ref:")

    def head_ref_name(self) -> Optional[str]:
        head = self.read_head()
        if head.startswith("ref:"):
            return head.split(":", 1)[1].strip()
        return None

    def head_commit_ref(self) -> Optional[str]:
        head = self.read_head()
        if head.startswith("ref:"):
            return head.split(":", 1)[1].strip()
        return head or None

    def default_user(self) -> tuple[str, Optional[str]]:
        # Very small config parser for MVP (key = "value")
        name = os.environ.get("ZVCS_AUTHOR_NAME") or os.environ.get("GIT_AUTHOR_NAME") or os.environ.get("USERNAME") or "Unknown"
        email = os.environ.get("ZVCS_AUTHOR_EMAIL") or os.environ.get("GIT_AUTHOR_EMAIL")
        if self.paths.config_path.exists():
            for line in self.paths.config_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k == "name" and not os.environ.get("ZVCS_AUTHOR_NAME"):
                    name = v
                elif k == "email" and not os.environ.get("ZVCS_AUTHOR_EMAIL"):
                    email = v
        return name, email
