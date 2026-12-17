from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path

from ..utils.fs import normalize_relpath


@dataclass(frozen=True)
class IgnoreRule:
    pattern: str
    negated: bool = False
    directory_only: bool = False

    def matches(self, rel_path: str, is_dir: bool) -> bool:
        path = normalize_relpath(rel_path)
        name = path.split("/")[-1]
        pat = self.pattern

        if self.directory_only and not is_dir:
            # A directory rule can also match the directory itself when checked as dir.
            # For files, allow match if the file is under that directory via parent checks handled elsewhere.
            pass

        # If pattern contains '/', match against full relative path; else against basename.
        target = path if "/" in pat.strip("/") else name
        candidate = pat.rstrip("/") if self.directory_only else pat

        if "/" in candidate:
            # Anchored to repo root in our simple implementation.
            candidate = candidate.lstrip("/")
            return fnmatch(target, candidate) or fnmatch(path, candidate)
        return fnmatch(target, candidate)


class IgnoreMatcher:
    def __init__(self, rules: list[IgnoreRule] | None = None):
        self.rules = rules or []

    @classmethod
    def from_text(cls, text: str) -> "IgnoreMatcher":
        rules: list[IgnoreRule] = []
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            negated = line.startswith("!")
            if negated:
                line = line[1:].strip()
            directory_only = line.endswith("/")
            line = line.replace("\\", "/")
            while line.startswith("./"):
                line = line[2:]
            line = line.lstrip("/")
            if not line:
                continue
            rules.append(IgnoreRule(pattern=line, negated=negated, directory_only=directory_only))
        return cls(rules)

    @classmethod
    def from_file(cls, path: Path) -> "IgnoreMatcher":
        if not path.exists():
            return cls([])
        return cls.from_text(path.read_text(encoding="utf-8", errors="ignore"))

    def is_ignored(self, rel_path: str, is_dir: bool) -> bool:
        path = normalize_relpath(rel_path)
        if path == ".zvcs" or path.startswith(".zvcs/"):
            return True

        ignored = False
        # Directory-only rules should also ignore descendants; we handle by checking parent prefixes.
        for rule in self.rules:
            matched = False
            if rule.directory_only:
                # Match the directory itself or any descendant path.
                pat = rule.pattern.rstrip("/")
                if "/" in pat:
                    base = pat.lstrip("/")
                    if path == base or path.startswith(base + "/"):
                        matched = True
                    elif fnmatch(path, base) or fnmatch(path, base + "/*"):
                        matched = True
                else:
                    # basename directory rule: match any path segment named pat
                    parts = path.split("/")
                    if pat in parts:
                        # If it's a directory segment match, ignore that dir and descendants.
                        idx = parts.index(pat)
                        # match if the segment is a dir in context; approximate: ignore when segment appears.
                        matched = True
            else:
                matched = rule.matches(path, is_dir=is_dir)
                if not matched and is_dir:
                    # also try matching without dir flag nuances
                    matched = rule.matches(path, is_dir=True)

            if matched:
                ignored = not rule.negated
        return ignored
