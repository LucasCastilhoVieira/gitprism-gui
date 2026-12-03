"""Stage or unstage one hunk, or some lines of a hunk, of a single file. No UI dependency.

The diff of the file is parsed, a smaller patch is built from the chosen
hunk/lines and applied to the index with `git apply --cached --recount`
(`--reverse` to unstage). The working tree is never touched. The diff is read
again right before applying and has to match what the user was looking at.
"""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from gitprism.git.errors import GitPrismError
from gitprism.git.models import FileChange, Group
from gitprism.git.runner import GitRunner

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")
MAX_PATCH_LINES = 20000

MSG_BINARY = "Arquivo binário: só dá para fazer stage do arquivo inteiro."
MSG_MULTI = "O diff tem mais de um arquivo."
MSG_NO_HUNKS = "Este diff não tem trechos (hunks) para separar."
MSG_NO_HUNK = "Coloque o cursor dentro de um trecho do diff."
MSG_NO_LINES = "Selecione ao menos uma linha adicionada ou removida."
MSG_STALE = "O arquivo mudou desde que o diff foi exibido. O diff foi atualizado; tente de novo."
MSG_GROUP = "Só arquivos modificados (Staged ou Não staged) têm trechos separáveis."
MSG_RENAME = "Arquivo renomeado: faça stage do arquivo inteiro."
MSG_TRUNCATED = "O diff é grande demais e foi truncado: faça stage do arquivo inteiro."


class PatchError(GitPrismError):
    """The hunk or lines cannot be staged."""


@dataclass(frozen=True)
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    tail: str  # section heading git prints after the second `@@`
    first: int  # index of the `@@` line in the diff
    lines: tuple[str, ...]  # body lines, each starting with ' ', '+', '-' or '\'

    @property
    def end(self) -> int:
        """Index just after the last line of the hunk."""
        return self.first + 1 + len(self.lines)

    def contains(self, index: int) -> bool:
        return self.first <= index < self.end

    def change_indexes(self) -> list[int]:
        """Diff line indexes of the added/removed lines."""
        return [self.first + 1 + i for i, line in enumerate(self.lines) if line[:1] in "+-"]


@dataclass(frozen=True)
class FileDiff:
    header: tuple[str, ...]
    hunks: tuple[Hunk, ...]

    def hunk_at(self, index: int) -> int | None:
        for number, hunk in enumerate(self.hunks):
            if hunk.contains(index):
                return number
        return None


def parse_file_diff(text: str) -> FileDiff:
    """Parse the diff of one text file; raises `PatchError` otherwise."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if any(line.startswith(("Binary files ", "GIT binary patch")) for line in lines):
        raise PatchError(MSG_BINARY)
    if sum(1 for line in lines if line.startswith("diff --git ")) > 1:
        raise PatchError(MSG_MULTI)
    header: list[str] = []
    index = 0
    while index < len(lines) and not lines[index].startswith("@@"):
        header.append(lines[index])
        index += 1
    hunks: list[Hunk] = []
    while index < len(lines):
        match = HUNK_RE.match(lines[index])
        if match is None:
            raise PatchError(f"Trecho inválido no diff: {lines[index][:60]}")
        old_start, old_count, new_start, new_count, tail = match.groups()
        old_left = int(old_count) if old_count is not None else 1
        new_left = int(new_count) if new_count is not None else 1
        first = index
        index += 1
        body: list[str] = []
        while index < len(lines) and (old_left > 0 or new_left > 0 or lines[index][:1] == "\\"):
            line = lines[index]
            kind = line[:1]
            if kind == "\\":
                pass
            elif kind == "+":
                new_left -= 1
            elif kind == "-":
                old_left -= 1
            else:  # context (git always writes the leading space)
                old_left -= 1
                new_left -= 1
                if kind != " ":
                    line = " " + line
            body.append(line)
            index += 1
        hunks.append(
            Hunk(
                int(old_start),
                int(old_count) if old_count is not None else 1,
                int(new_start),
                int(new_count) if new_count is not None else 1,
                tail,
                first,
                tuple(body),
            )
        )
    if not hunks:
        raise PatchError(MSG_NO_HUNKS)
    return FileDiff(tuple(header), tuple(hunks))


def _partial_body(hunk: Hunk, selected: Collection[int], *, reverse: bool) -> list[str]:
    """Body of the hunk keeping only the selected changes.

    Forward (stage): an unselected `+` is dropped and an unselected `-` stays as
    context, because the index keeps those lines as they are. Reverse (unstage,
    applied with `--reverse`): the mirror image.
    """
    chosen = set(selected)
    body: list[str] = []
    previous_kept = True
    for offset, line in enumerate(hunk.lines):
        kind = line[:1]
        index = hunk.first + 1 + offset
        if kind == "\\":
            if previous_kept:
                body.append(line)
            continue
        previous_kept = True
        if kind == " " or index in chosen:
            body.append(line)
        elif kind == "+":
            if reverse:
                body.append(" " + line[1:])
            else:
                previous_kept = False
        else:  # "-"
            if reverse:
                previous_kept = False
            else:
                body.append(" " + line[1:])
    return body


def _partial_header(header: tuple[str, ...]) -> list[str]:
    """Header for a partial patch of a new or deleted file: the file still exists afterwards."""
    path = next(
        (line[6:] for line in header if line.startswith(("+++ b/", "--- a/"))),
        None,
    )
    if path is None:
        return list(header)
    result: list[str] = []
    for line in header:
        if line.startswith(("new file mode ", "deleted file mode ")):
            continue
        if line == "--- /dev/null":
            line = f"--- a/{path}"
        elif line == "+++ /dev/null":
            line = f"+++ b/{path}"
        result.append(line)
    return result


def build_patch(
    diff: FileDiff,
    hunk_number: int,
    selected: Collection[int] | None = None,
    *,
    reverse: bool = False,
) -> str:
    """Patch with one hunk (or only the `selected` diff lines of it)."""
    hunk = diff.hunks[hunk_number]
    if selected is None:
        body = list(hunk.lines)
        head = f"@@ -{hunk.old_start},{hunk.old_count} +{hunk.new_start},{hunk.new_count} @@"
        head += hunk.tail
    else:
        if not set(selected) & set(hunk.change_indexes()):
            raise PatchError(MSG_NO_LINES)
        body = _partial_body(hunk, selected, reverse=reverse)
        old = sum(1 for line in body if line[:1] in " -")
        new = sum(1 for line in body if line[:1] in " +")
        # git locates the hunk by the side it applies to: the old side going
        # forward, the new side with --reverse. Both starts are set to that one.
        start = hunk.new_start if reverse else hunk.old_start
        head = f"@@ -{start},{old} +{start},{new} @@{hunk.tail}"
        return "\n".join([*_partial_header(diff.header), head, *body]) + "\n"
    return "\n".join([*diff.header, head, *body]) + "\n"


class PatchService:
    def __init__(self, runner: GitRunner) -> None:
        self._runner = runner

    def read_diff(self, change: FileChange) -> str:
        """The raw diff the GUI shows for `change` (same command as `GitService.diff`)."""
        self._check(change)
        args = ["diff", "--no-color", "--no-ext-diff"]
        if change.group is Group.STAGED:
            args.append("--cached")
        return self._runner.run([*args, "--", change.path]).stdout

    @staticmethod
    def _check(change: FileChange) -> None:
        if change.group not in (Group.STAGED, Group.UNSTAGED):
            raise PatchError(MSG_GROUP)
        if change.orig_path is not None or "R" in change.code or "C" in change.code:
            raise PatchError(MSG_RENAME)
        if not change.path or "\0" in change.path:
            raise PatchError(MSG_GROUP)

    def apply(
        self,
        change: FileChange,
        shown_diff: str,
        hunk_number: int,
        selected: Collection[int] | None = None,
    ) -> None:
        """Stage (or, for a staged change, unstage) a hunk or some of its lines."""
        self._check(change)
        current = self.read_diff(change)
        if current != shown_diff:
            raise PatchError(MSG_STALE)
        if current.count("\n") > MAX_PATCH_LINES:
            raise PatchError(MSG_TRUNCATED)
        diff = parse_file_diff(current)
        if not 0 <= hunk_number < len(diff.hunks):
            raise PatchError(MSG_NO_HUNK)
        reverse = change.group is Group.STAGED
        patch = build_patch(diff, hunk_number, selected, reverse=reverse)
        handle, name = tempfile.mkstemp(suffix=".patch", prefix="gitprism-")
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
                stream.write(patch)
            args = ["apply", "--cached", "--recount", "--whitespace=nowarn"]
            if reverse:
                args.append("--reverse")
            self._runner.run([*args, name])
        finally:
            Path(name).unlink(missing_ok=True)
