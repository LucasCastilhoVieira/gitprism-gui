"""Classification of diff lines (no Qt dependency)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from gitprism.git.models import DiffResult

MAX_LINE_CHARS = 5000
TRUNCATED_LINE_SUFFIX = "… (linha truncada)"
MSG_NO_SELECTION = "Selecione um arquivo para ver o diff"
MSG_NO_COMMIT = "Selecione um commit para ver o diff"
MSG_BINARY = "Arquivo binário, diff não disponível"
MSG_EMPTY = "Sem diferenças para exibir"
MSG_LOADING = "Carregando diff…"


class LineKind(Enum):
    ADDED = "added"
    REMOVED = "removed"
    HUNK = "hunk"
    HEADER = "header"
    FILE_HEADER = "file_header"
    CONTEXT = "context"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True)
class Segment:
    """Run of consecutive lines of the same kind; `text` ends with a newline."""

    text: str
    kind: LineKind


def classify_line(line: str) -> LineKind:
    if line.startswith(("diff ", "index ", "+++", "---")):
        return LineKind.HEADER
    if line.startswith("@@"):
        return LineKind.HUNK
    if line.startswith("+"):
        return LineKind.ADDED
    if line.startswith("-"):
        return LineKind.REMOVED
    return LineKind.CONTEXT


def limit_line(line: str) -> str:
    """Cut huge lines for display only."""
    if len(line) > MAX_LINE_CHARS:
        return line[:MAX_LINE_CHARS] + TRUNCATED_LINE_SUFFIX
    return line


def build_segments(result: DiffResult) -> list[Segment]:
    """Convert a `DiffResult` into display-ready segments (plain text)."""
    if result.binary:
        return [Segment(MSG_BINARY + "\n", LineKind.INFO)]
    if not result.text.strip():
        return [Segment(MSG_EMPTY + "\n", LineKind.INFO)]
    lines = result.text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    segments: list[Segment] = []
    current_kind: LineKind | None = None
    buffer: list[str] = []
    for raw in lines:
        kind = classify_line(raw)
        if kind is not current_kind and buffer:
            segments.append(Segment("\n".join(buffer) + "\n", current_kind or LineKind.CONTEXT))
            buffer = []
        current_kind = kind
        buffer.append(limit_line(raw))
    if buffer:
        segments.append(Segment("\n".join(buffer) + "\n", current_kind or LineKind.CONTEXT))
    if result.omitted_lines:
        notice = f"\nDiff truncado ({result.omitted_lines} linhas omitidas)\n"
        segments.append(Segment(notice, LineKind.WARNING))
    return segments
