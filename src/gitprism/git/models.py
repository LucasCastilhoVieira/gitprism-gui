"""Typed models returned by the git service."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Group(Enum):
    """Group of a file in the status list."""

    STAGED = "staged"
    UNSTAGED = "unstaged"
    UNTRACKED = "untracked"
    CONFLICT = "conflict"


@dataclass(frozen=True)
class FileChange:
    """A changed file in a specific group."""

    path: str
    code: str
    group: Group
    orig_path: str | None = None

    @property
    def paths(self) -> tuple[str, ...]:
        """Paths involved (destination and, for renames, source)."""
        if self.orig_path is None:
            return (self.path,)
        return (self.path, self.orig_path)

    @property
    def label(self) -> str:
        if self.orig_path is not None:
            return f"{self.orig_path} → {self.path}"
        return self.path


@dataclass(frozen=True)
class StatusSnapshot:
    """Repository state at a point in time."""

    branch: str | None
    detached: bool
    head_short: str | None
    upstream: str | None
    ahead: int
    behind: int
    has_commits: bool
    changes: tuple[FileChange, ...]

    def _group(self, group: Group) -> tuple[FileChange, ...]:
        return tuple(c for c in self.changes if c.group is group)

    @property
    def staged(self) -> tuple[FileChange, ...]:
        return self._group(Group.STAGED)

    @property
    def unstaged(self) -> tuple[FileChange, ...]:
        return self._group(Group.UNSTAGED)

    @property
    def untracked(self) -> tuple[FileChange, ...]:
        return self._group(Group.UNTRACKED)

    @property
    def conflicts(self) -> tuple[FileChange, ...]:
        return self._group(Group.CONFLICT)


@dataclass(frozen=True)
class Branch:
    name: str
    current: bool


@dataclass(frozen=True)
class Commit:
    full_hash: str
    author: str
    relative_date: str
    absolute_date: str
    subject: str
    message: str
    author_email: str = ""
    parents: tuple[str, ...] = ()
    refs: tuple[str, ...] = ()

    @property
    def short_hash(self) -> str:
        return self.full_hash[:7]

    @property
    def is_merge(self) -> bool:
        return len(self.parents) > 1


@dataclass(frozen=True)
class DiffResult:
    """Diff of a file, already truncated when needed."""

    text: str
    binary: bool = False
    omitted_lines: int = 0


class LogFilterKind(Enum):
    """Field searched in the history."""

    MESSAGE = "message"
    AUTHOR = "author"
    HASH = "hash"
    PATH = "path"


@dataclass(frozen=True)
class LogFilter:
    """`log` filter: a field and the literal text to look for."""

    kind: LogFilterKind
    text: str


@dataclass(frozen=True)
class LocalCommits:
    """Commits not on any remote branch yet (only meaningful when a remote exists)."""

    has_remote: bool
    hashes: frozenset[str]
    truncated: bool = False


@dataclass(frozen=True)
class FileStat:
    """A file changed by a commit (status A, M, D, R or T)."""

    path: str
    status: str
    orig_path: str | None = None
    additions: int = 0
    deletions: int = 0
    binary: bool = False

    @property
    def paths(self) -> tuple[str, ...]:
        """Paths involved (destination and, for renames, source)."""
        if self.orig_path is None:
            return (self.path,)
        return (self.path, self.orig_path)
