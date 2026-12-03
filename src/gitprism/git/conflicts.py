"""Merge conflicts: parse conflict markers and write a resolution. No UI dependency.

Only files that git lists as unmerged are touched, and only inside the
repository. Resolving writes the file and stages it (`git add`).
"""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from gitprism.git.errors import GitPrismError
from gitprism.git.runner import GitRunner

MAX_CONFLICT_BYTES = 2_000_000
_OURS = re.compile(r"<{7}(?: (.*))?\r?\n?")
_BASE = re.compile(r"\|{7}(?: (.*))?\r?\n?")
_SEP = re.compile(r"={7}\r?\n?")
_THEIRS = re.compile(r">{7}(?: (.*))?\r?\n?")

MSG_NOT_CONFLICTED = "O arquivo não está em conflito: {path}"
MSG_BINARY = "Arquivo binário ou que não é UTF-8: resolva fora do gitprism."
MSG_TOO_BIG = "Arquivo grande demais para o resolvedor."
MSG_NO_MARKERS = "Não há marcadores de conflito no arquivo (conflito de exclusão ou de modo)."
MSG_CHANGED = "O arquivo mudou no disco desde que foi aberto. Abra o conflito de novo."
MSG_CHOICES = "Escolha uma resolução para cada conflito."
MSG_OUTSIDE = "Caminho fora do repositório: {path}"
MSG_MALFORMED = "Marcadores de conflito incompletos no arquivo."


class ConflictError(GitPrismError):
    """The conflict cannot be resolved by the in-app resolver."""


class Choice(Enum):
    OURS = "ours"
    THEIRS = "theirs"
    BOTH = "both"  # ours, then theirs
    BOTH_REVERSED = "both_reversed"  # theirs, then ours


@dataclass(frozen=True)
class Hunk:
    """A conflicting region. Lines keep their line endings."""

    ours: tuple[str, ...]
    theirs: tuple[str, ...]
    base: tuple[str, ...] | None = None
    ours_label: str = ""
    theirs_label: str = ""


@dataclass(frozen=True)
class ConflictFile:
    path: str
    parts: tuple[str | Hunk, ...]  # plain text chunks and hunks, in file order
    fingerprint: int  # hash of the bytes read, to detect edits made meanwhile

    @property
    def hunks(self) -> tuple[Hunk, ...]:
        return tuple(p for p in self.parts if isinstance(p, Hunk))


def parse_conflicts(text: str) -> tuple[str | Hunk, ...]:
    """Split `text` into plain chunks and conflict hunks (supports diff3 style)."""
    parts: list[str | Hunk] = []
    plain: list[str] = []
    lines = text.splitlines(keepends=True)
    index = 0
    while index < len(lines):
        match = _OURS.fullmatch(lines[index])
        if match is None:
            plain.append(lines[index])
            index += 1
            continue
        ours_label = (match.group(1) or "").strip()
        ours: list[str] = []
        base: list[str] | None = None
        theirs: list[str] = []
        theirs_label = ""
        section = "ours"
        index += 1
        closed = False
        while index < len(lines):
            line = lines[index]
            index += 1
            if section == "ours" and _BASE.fullmatch(line):
                section, base = "base", []
            elif section in ("ours", "base") and _SEP.fullmatch(line):
                section = "theirs"
            elif section == "theirs" and (end := _THEIRS.fullmatch(line)) is not None:
                theirs_label = (end.group(1) or "").strip()
                closed = True
                break
            elif section == "ours":
                ours.append(line)
            elif section == "base" and base is not None:
                base.append(line)
            else:
                theirs.append(line)
        if not closed:
            raise ConflictError(MSG_MALFORMED)
        if plain:
            parts.append("".join(plain))
            plain = []
        parts.append(
            Hunk(
                tuple(ours),
                tuple(theirs),
                tuple(base) if base is not None else None,
                ours_label,
                theirs_label,
            )
        )
    if plain:
        parts.append("".join(plain))
    return tuple(parts)


def choose(hunk: Hunk, choice: Choice) -> str:
    ours, theirs = "".join(hunk.ours), "".join(hunk.theirs)
    if choice is Choice.OURS:
        return ours
    if choice is Choice.THEIRS:
        return theirs
    if choice is Choice.BOTH:
        return ours + _join_gap(ours) + theirs
    return theirs + _join_gap(theirs) + ours


def _join_gap(first: str) -> str:
    """A newline when the first block does not end with one (last line without EOL)."""
    return "" if not first or first.endswith("\n") else "\n"


def render(parts: tuple[str | Hunk, ...], choices: list[Choice | str]) -> str:
    """Build the resolved text. A `str` choice is used verbatim (manual edit)."""
    hunks = [p for p in parts if isinstance(p, Hunk)]
    if len(choices) != len(hunks):
        raise ConflictError(MSG_CHOICES)
    out: list[str] = []
    picked = iter(choices)
    for part in parts:
        if isinstance(part, Hunk):
            choice = next(picked)
            out.append(choice if isinstance(choice, str) else choose(part, choice))
        else:
            out.append(part)
    return "".join(out)


class ConflictService:
    def __init__(self, runner: GitRunner) -> None:
        self._runner = runner

    def unmerged_paths(self) -> list[str]:
        out = self._runner.run(["diff", "--name-only", "--diff-filter=U", "-z"]).stdout
        return sorted({p for p in out.split("\0") if p})

    def _check(self, path: str) -> Path:
        if path not in self.unmerged_paths():
            raise ConflictError(MSG_NOT_CONFLICTED.format(path=path))
        root = self._runner.cwd.resolve()
        full = (root / path).resolve()
        if not full.is_relative_to(root):
            raise ConflictError(MSG_OUTSIDE.format(path=path))
        return full

    def _read(self, full: Path) -> tuple[str, int]:
        if full.stat().st_size > MAX_CONFLICT_BYTES:
            raise ConflictError(MSG_TOO_BIG)
        raw = full.read_bytes()
        if b"\0" in raw:
            raise ConflictError(MSG_BINARY)
        try:
            return raw.decode("utf-8"), hash(raw)
        except UnicodeDecodeError as exc:
            raise ConflictError(MSG_BINARY) from exc

    def load(self, path: str) -> ConflictFile:
        """Parse the conflict markers of an unmerged file."""
        full = self._check(path)
        if not full.is_file():
            raise ConflictError(MSG_NO_MARKERS)
        text, fingerprint = self._read(full)
        parts = parse_conflicts(text)
        if not any(isinstance(p, Hunk) for p in parts):
            raise ConflictError(MSG_NO_MARKERS)
        return ConflictFile(path, parts, fingerprint)

    def resolve(self, conflict: ConflictFile, choices: list[Choice | str]) -> None:
        """Write the resolved file and stage it."""
        full = self._check(conflict.path)
        _text, fingerprint = self._read(full)
        if fingerprint != conflict.fingerprint:
            raise ConflictError(MSG_CHANGED)
        resolved = render(conflict.parts, choices)
        self._write(full, resolved)
        self._runner.run(["add", "--", conflict.path])

    def take_side(self, path: str, *, theirs: bool) -> None:
        """Whole-file resolution: keep the current (ours) or incoming (theirs) version."""
        self._check(path)
        self._runner.run(["checkout", "--theirs" if theirs else "--ours", "--", path])
        self._runner.run(["add", "--", path])

    def delete(self, path: str) -> None:
        """Whole-file resolution: remove the file."""
        self._check(path)
        self._runner.run(["rm", "--quiet", "--", path])

    @staticmethod
    def _write(full: Path, text: str) -> None:
        """Replace the file keeping its permissions (write to a temp file, then rename)."""
        mode = full.stat().st_mode
        fd, tmp = tempfile.mkstemp(dir=full.parent, prefix=".gitprism-")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(text.encode("utf-8"))
            os.chmod(tmp, mode & 0o7777)
            os.replace(tmp, full)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
