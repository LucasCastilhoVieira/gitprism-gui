"""Everyday helpers for the Changes tab: line counts, group staging, `.gitignore`, untracked files.

No UI dependency. Only `git add`, `git restore --staged`, `git diff --numstat`
and `git ls-files` are run; files are never deleted here.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import PurePosixPath

from gitprism.git.errors import GitPrismError
from gitprism.git.models import FileChange, Group
from gitprism.git.runner import GitRunner
from gitprism.git.service import parse_numstat

MAX_UNTRACKED_COUNTED = 200
MAX_COUNTED_BYTES = 512 * 1024

MSG_NO_EXTENSION = "O arquivo não tem extensão."
MSG_AT_ROOT = "O arquivo está na raiz do repositório: não há pasta para ignorar."
MSG_BAD_PATH = "Caminho inválido."


class IgnoreError(GitPrismError):
    """The `.gitignore` rule cannot be created."""


@dataclass(frozen=True)
class LineStat:
    """Lines added and removed in a file (`binary` files have no counts)."""

    added: int = 0
    removed: int = 0
    binary: bool = False


StatMap = dict[tuple[Group, str], LineStat]


class IgnoreMode(Enum):
    FILE = "file"
    EXTENSION = "extension"
    FOLDER = "folder"


_ESCAPE_RE = re.compile(r"([\\*?\[\]])")


def _escape(text: str) -> str:
    # Every rule starts with "/" or "*", so a leading "#" or "!" is already literal.
    escaped = _ESCAPE_RE.sub(r"\\\1", text)
    if escaped.endswith(" "):
        escaped = escaped[:-1] + "\\ "
    return escaped


def gitignore_pattern(path: str, mode: IgnoreMode) -> str:
    """The `.gitignore` line that ignores `path` (relative, `/`-separated) in `mode`."""
    if not path or "\0" in path or "\n" in path or path.startswith("/"):
        raise IgnoreError(MSG_BAD_PATH)
    posix = PurePosixPath(path)
    if mode is IgnoreMode.FILE:
        return "/" + _escape(path)
    if mode is IgnoreMode.EXTENSION:
        if not posix.suffix or posix.name == posix.suffix:
            raise IgnoreError(MSG_NO_EXTENSION)
        return "*" + _escape(posix.suffix)
    parent = str(posix.parent)
    if parent in ("", "."):
        raise IgnoreError(MSG_AT_ROOT)
    return "/" + _escape(parent) + "/"


def count_lines(data: bytes) -> LineStat:
    """Added-lines count of a new file (what `git diff` would show)."""
    if b"\0" in data[:8000]:
        return LineStat(binary=True)
    if not data:
        return LineStat()
    lines = data.count(b"\n") + (0 if data.endswith(b"\n") else 1)
    return LineStat(added=lines)


class ChangeService:
    def __init__(self, runner: GitRunner) -> None:
        self._runner = runner

    def stats(self, changes: Sequence[FileChange]) -> StatMap:
        """Lines added/removed per (group, path). Untracked files are counted from disk."""
        result: StatMap = {}
        for group, extra in ((Group.UNSTAGED, []), (Group.STAGED, ["--cached"])):
            if not any(c.group is group for c in changes):
                continue
            out = self._runner.run(
                ["diff", "--numstat", "-z", "--no-ext-diff", *extra, "--"], ok_codes=(0, 1)
            ).stdout
            for name, added, removed, binary in parse_numstat(out):
                result[(group, name)] = LineStat(added, removed, binary)
        untracked = [c for c in changes if c.group is Group.UNTRACKED]
        for change in untracked[:MAX_UNTRACKED_COUNTED]:
            path = self._runner.cwd / change.path
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                if path.stat().st_size > MAX_COUNTED_BYTES:
                    continue
                result[(Group.UNTRACKED, change.path)] = count_lines(path.read_bytes())
            except OSError:
                continue
        return result

    def stage_many(self, changes: Sequence[FileChange]) -> None:
        paths = [p for change in changes for p in change.paths]
        if paths:
            self._runner.run(["add", "--", *paths])

    def unstage_many(self, changes: Sequence[FileChange], *, has_commits: bool) -> None:
        paths = [p for change in changes for p in change.paths]
        if not paths:
            return
        if has_commits:
            self._runner.run(["restore", "--staged", "--", *paths])
        else:
            self._runner.run(["rm", "--cached", "-r", "--quiet", "--", *paths])

    def untracked_files(self) -> list[str]:
        """Untracked files that are not ignored, sorted."""
        out = self._runner.run(["ls-files", "--others", "--exclude-standard", "-z"]).stdout
        return sorted(path for path in out.split("\0") if path)

    def is_ignored(self, path: str) -> bool:
        result = self._runner.run(
            ["check-ignore", "-q", "--no-index", "--", path],
            ok_codes=(0, 1),
            env={"GIT_LITERAL_PATHSPECS": "0"},  # check-ignore rejects the `literal` magic
        )
        return result.returncode == 0

    def ignore(self, path: str, mode: IgnoreMode) -> tuple[str, bool]:
        """Add the rule to the root `.gitignore`; returns (rule, added).

        `added` is False when the exact rule was already there.
        """
        rule = gitignore_pattern(path, mode)
        target = self._runner.cwd / ".gitignore"
        raw = target.read_bytes() if target.exists() else b""
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise IgnoreError("O .gitignore não é UTF-8: edite-o à mão.") from exc
        if rule in text.splitlines():
            return rule, False
        newline = "\r\n" if "\r\n" in text else "\n"
        if text and not text.endswith("\n"):
            text += newline
        target.write_bytes((text + rule + newline).encode("utf-8"))
        return rule, True
