from __future__ import annotations

import os
from pathlib import Path


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    ensure_dir(path.parent)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding=encoding, newline="\n")
    os.replace(tmp, path)


def atomic_write_bytes(path: Path, data: bytes) -> None:
    ensure_dir(path.parent)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def normalize_relpath(path: str) -> str:
    # Normalize to repo-relative POSIX-like path.
    p = path.replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    if p.startswith("/"):
        raise ValueError(f"Absolute paths are not allowed: {path}")
    # collapse duplicate slashes
    parts = [part for part in p.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise ValueError(f"Path escapes repository: {path}")
    return "/".join(parts)


def is_subpath(path: str, prefix: str) -> bool:
    path = normalize_relpath(path)
    prefix = normalize_relpath(prefix)
    return path == prefix or path.startswith(prefix + "/")
