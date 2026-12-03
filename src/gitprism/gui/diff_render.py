"""Prepare diff lines for VS Code-style display (no Qt dependency).

For each line computes: kind, old/new line numbers, syntax highlighting spans
(Pygments lexers only; nothing is executed) and changed-word spans between
pairs of `-`/`+` lines of the same hunk.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import PurePosixPath

from pygments.lexer import Lexer
from pygments.lexers import get_lexer_for_filename
from pygments.token import Comment, Keyword, Name, Number, Operator, String, _TokenType
from pygments.util import ClassNotFound

from gitprism.gui.diff_format import LineKind, Segment, limit_line

MAX_HIGHLIGHT_LINES = 5000
MAX_HIGHLIGHT_LINE_CHARS = 1000
MIN_WORD_SIMILARITY = 0.3
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
WORD_RE = re.compile(r"\w+|\s+|[^\w\s]")


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    role: str


@dataclass(frozen=True)
class RenderedLine:
    text: str
    kind: LineKind
    old_no: int | None = None
    new_no: int | None = None
    syntax: tuple[Span, ...] = ()
    words: tuple[tuple[int, int], ...] = ()


_ROLES: tuple[tuple[_TokenType, str], ...] = (
    (Keyword.Type, "type"),
    (Keyword, "keyword"),
    (Operator.Word, "keyword"),
    (Name.Builtin.Pseudo, "keyword"),
    (Name.Function, "function"),
    (Name.Decorator, "function"),
    (Name.Builtin, "function"),
    (Name.Class, "type"),
    (Name.Namespace, "type"),
    (String, "string"),
    (Number, "number"),
    (Comment, "comment"),
)


def _role(token: _TokenType) -> str | None:
    for parent, role in _ROLES:
        if parent.__contains__(token):
            return role
    return None


@lru_cache(maxsize=64)
def lexer_for(path: str) -> Lexer | None:
    """Pygments lexer for the file name; `None` if there is none."""
    name = PurePosixPath(path).name
    if not name:
        return None
    try:
        return get_lexer_for_filename(name, stripnl=False, stripall=False, ensurenl=False)
    except ClassNotFound:
        return None


def syntax_spans(lexer: Lexer, code: str, offset: int) -> tuple[Span, ...]:
    """Colored spans of one line of code, shifted by `offset`."""
    spans: list[Span] = []
    position = offset
    for token, value in lexer.get_tokens(code):
        role = _role(token)
        end = position + len(value)
        if role is not None and value.strip():
            spans.append(Span(position, end, role))
        position = end
    return tuple(spans)


Ranges = tuple[tuple[int, int], ...]


def word_changes(old: str, new: str) -> tuple[Ranges, Ranges]:
    """Changed ranges (start, end) in `old` and in `new`, word by word."""
    a = WORD_RE.findall(old)
    b = WORD_RE.findall(new)
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    if matcher.ratio() < MIN_WORD_SIMILARITY:
        return (), ()
    a_pos = [0]
    for token in a:
        a_pos.append(a_pos[-1] + len(token))
    b_pos = [0]
    for token in b:
        b_pos.append(b_pos[-1] + len(token))
    old_ranges: list[tuple[int, int]] = []
    new_ranges: list[tuple[int, int]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if i2 > i1:
            old_ranges.append((a_pos[i1], a_pos[i2]))
        if j2 > j1:
            new_ranges.append((b_pos[j1], b_pos[j2]))
    return tuple(old_ranges), tuple(new_ranges)


def _path_from_header(line: str) -> str | None:
    for prefix in ("+++ ", "--- "):
        if line.startswith(prefix):
            name = line[len(prefix) :].strip().strip('"')
            if name == "/dev/null":
                return None
            return name[2:] if name[:2] in ("a/", "b/") else name
    return None


class _Builder:
    def __init__(self, highlight: bool) -> None:
        self.highlight = highlight
        self.lines: list[RenderedLine] = []
        self.path: str | None = None
        self.old_no = 0
        self.new_no = 0
        self.old_left = 0
        self.new_left = 0
        self.removed: list[int] = []
        self.added: list[int] = []

    def in_hunk(self) -> bool:
        return self.old_left > 0 or self.new_left > 0

    def flush_pairs(self) -> None:
        if self.highlight:
            for old_index, new_index in zip(self.removed, self.added, strict=False):
                old, new = self.lines[old_index], self.lines[new_index]
                if max(len(old.text), len(new.text)) > MAX_HIGHLIGHT_LINE_CHARS:
                    continue
                old_ranges, new_ranges = word_changes(old.text[1:], new.text[1:])
                self.lines[old_index] = _with_words(old, old_ranges)
                self.lines[new_index] = _with_words(new, new_ranges)
        self.removed = []
        self.added = []

    def syntax(self, text: str) -> tuple[Span, ...]:
        if not self.highlight or self.path is None or len(text) > MAX_HIGHLIGHT_LINE_CHARS:
            return ()
        lexer = lexer_for(self.path)
        return syntax_spans(lexer, text[1:], 1) if lexer is not None else ()

    def add(self, text: str, kind: LineKind) -> None:
        if kind in (LineKind.FILE_HEADER, LineKind.INFO, LineKind.WARNING):
            self.flush_pairs()
            self.old_left = self.new_left = 0
            self.lines.append(RenderedLine(text, kind))
            return
        if self.in_hunk() and not text.startswith("\\"):
            self.add_hunk_line(text)
            return
        if self.in_hunk():  # "\\ No newline at end of file"
            self.lines.append(RenderedLine(text, LineKind.HEADER))
            return
        self.flush_pairs()
        match = HUNK_RE.match(text)
        if match:
            self.old_no = int(match.group(1))
            self.new_no = int(match.group(3))
            self.old_left = int(match.group(2) or "1")
            self.new_left = int(match.group(4) or "1")
            self.lines.append(RenderedLine(text, LineKind.HUNK))
            return
        if text.startswith("diff "):
            self.path = None
        path = _path_from_header(text)
        if path is not None:
            self.path = path
        meta = LineKind.CONTEXT if not text else LineKind.HEADER
        self.lines.append(RenderedLine(text, meta))

    def add_hunk_line(self, text: str) -> None:
        marker = text[:1]
        if marker == "-":
            if self.added:
                self.flush_pairs()
            self.removed.append(len(self.lines))
            line = RenderedLine(
                text, LineKind.REMOVED, old_no=self.old_no, syntax=self.syntax(text)
            )
            self.old_no += 1
            self.old_left -= 1
        elif marker == "+":
            self.added.append(len(self.lines))
            line = RenderedLine(text, LineKind.ADDED, new_no=self.new_no, syntax=self.syntax(text))
            self.new_no += 1
            self.new_left -= 1
        else:
            self.flush_pairs()
            line = RenderedLine(
                text,
                LineKind.CONTEXT,
                old_no=self.old_no,
                new_no=self.new_no,
                syntax=self.syntax(text),
            )
            self.old_no += 1
            self.new_no += 1
            self.old_left -= 1
            self.new_left -= 1
        self.lines.append(line)
        if not self.in_hunk():
            self.flush_pairs()


def _with_words(line: RenderedLine, ranges: Ranges) -> RenderedLine:
    shifted = tuple((start + 1, end + 1) for start, end in ranges)
    return RenderedLine(line.text, line.kind, line.old_no, line.new_no, line.syntax, shifted)


def render_lines(segments: list[Segment]) -> list[RenderedLine]:
    """Convert diff segments into lines ready to draw."""
    raw: list[tuple[str, LineKind]] = []
    for segment in segments:
        text = segment.text[:-1] if segment.text.endswith("\n") else segment.text
        raw.extend((line, segment.kind) for line in text.split("\n"))
    builder = _Builder(highlight=len(raw) <= MAX_HIGHLIGHT_LINES)
    for text, kind in raw:
        builder.add(text, kind)
    builder.flush_pairs()
    return builder.lines


def render_file(path: str, text: str, title: str) -> list[RenderedLine]:
    """A whole file as numbered lines with syntax highlighting (one number column)."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    lexer = lexer_for(path) if len(lines) <= MAX_HIGHLIGHT_LINES else None
    out = [RenderedLine(title, LineKind.FILE_HEADER)]
    for number, raw in enumerate(lines, start=1):
        line = limit_line(raw.rstrip("\r"))
        spans: tuple[Span, ...] = ()
        if lexer is not None and len(line) <= MAX_HIGHLIGHT_LINE_CHARS:
            spans = syntax_spans(lexer, line, 0)
        out.append(RenderedLine(line, LineKind.CONTEXT, new_no=number, syntax=spans))
    return out
