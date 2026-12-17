from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from ..domain.errors import InvalidRefNameError, RefNotFoundError
from ..domain.models import RefRecord
from ..storage.db import RepoDB
from ..storage.repo import Repository, utc_now_iso


def _validate_ref_suffix(name: str) -> None:
    if not name or name.strip() != name:
        raise InvalidRefNameError(f"Invalid ref name: {name!r}")
    bad = [" ", "..", "@{", "\\", "~", "^", ":", "?", "*", "["]
    if any(b in name for b in bad) or name.startswith("/") or name.endswith("/") or name.endswith(".lock"):
        raise InvalidRefNameError(f"Invalid ref name: {name!r}")


def branch_ref(name: str) -> str:
    _validate_ref_suffix(name)
    return f"refs/heads/{name}"


def tag_ref(name: str) -> str:
    _validate_ref_suffix(name)
    return f"refs/tags/{name}"


def resolve_commit_ref(repo: Repository, db: RepoDB, name: str) -> str:
    # Accept full commit hash, branch name, tag name, full ref, or HEAD.
    name = name.strip()
    if not name:
        raise RefNotFoundError("Empty ref")

    if name.upper() == "HEAD":
        commit_id = get_head_commit_id(repo, db)
        if not commit_id:
            raise RefNotFoundError("HEAD does not point to a commit yet")
        return commit_id

    # Full ref
    ref = db.get_ref(name)
    if ref:
        return ref.commit_id

    # Branch
    ref = db.get_ref(branch_ref(name)) if is_simple_name(name) else None
    if ref:
        return ref.commit_id

    # Tag
    ref = db.get_ref(tag_ref(name)) if is_simple_name(name) else None
    if ref:
        return ref.commit_id

    # Commit hash (full or unique prefix)
    if is_hex_like(name):
        row = db.conn.execute("SELECT id FROM commits WHERE id = ?", (name,)).fetchone()
        if row:
            return row["id"]
        rows = db.conn.execute("SELECT id FROM commits WHERE id LIKE ? ORDER BY id LIMIT 20", (name + "%",)).fetchall()
        if len(rows) == 1:
            return rows[0]["id"]
        if len(rows) > 1:
            raise RefNotFoundError(f"Ambiguous commit prefix: {name}")

    raise RefNotFoundError(f"Cannot resolve ref/commit: {name}")


def is_simple_name(name: str) -> bool:
    try:
        _validate_ref_suffix(name)
        return True
    except InvalidRefNameError:
        return False


def is_hex_like(s: str) -> bool:
    return len(s) >= 4 and all(c in "0123456789abcdef" for c in s.lower())


def get_head_commit_id(repo: Repository, db: RepoDB) -> Optional[str]:
    head = repo.read_head()
    if not head:
        return None
    if head.startswith("ref:"):
        ref_name = head.split(":", 1)[1].strip()
        ref = db.get_ref(ref_name)
        return ref.commit_id if ref else None
    # detached
    if db.get_commit(head):
        return head
    # maybe unknown but keep raw
    return head
