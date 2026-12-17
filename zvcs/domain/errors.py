from __future__ import annotations

from dataclasses import dataclass


class ZvcsError(Exception):
    """Base error for user-facing failures."""


class RepoNotFoundError(ZvcsError):
    pass


class RepoAlreadyExistsError(ZvcsError):
    pass


class NothingToCommitError(ZvcsError):
    pass


class DirtyWorkspaceError(ZvcsError):
    pass


class RefNotFoundError(ZvcsError):
    pass


class InvalidRefNameError(ZvcsError):
    pass


@dataclass
class NotAFileError(ZvcsError):
    path: str

    def __str__(self) -> str:
        return f"Not a file: {self.path}"
