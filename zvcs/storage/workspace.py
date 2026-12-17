from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Iterator

from ..domain.ignore import IgnoreMatcher
from ..utils.fs import normalize_relpath


def iter_workspace_files(root: Path, ignore: IgnoreMatcher) -> Iterator[Path]:
    # Deterministic walk
    for dirpath, dirnames, filenames in os.walk(root):
        dirpath_p = Path(dirpath)
        rel_dir = "." if dirpath_p == root else normalize_relpath(dirpath_p.relative_to(root).as_posix())

        # Prune ignored directories (including .zvcs)
        pruned = []
        for d in sorted(dirnames):
            rel = normalize_relpath((Path(rel_dir) / d).as_posix()) if rel_dir != "." else d
            if ignore.is_ignored(rel, is_dir=True):
                continue
            pruned.append(d)
        dirnames[:] = pruned

        for name in sorted(filenames):
            p = dirpath_p / name
            rel = normalize_relpath(p.relative_to(root).as_posix())
            if ignore.is_ignored(rel, is_dir=False):
                continue
            yield p


def file_mode(path: Path) -> int:
    # Simplified mode tracking (executable bit on POSIX; normal file on Windows).
    m = path.stat().st_mode
    is_exec = bool(m & stat.S_IXUSR)
    return 0o100755 if is_exec else 0o100644
