"""Presentation of a commit's files and the per-file diff (no Qt)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from gitprism.git.models import DiffResult, FileStat
from gitprism.git.service import build_diff_result
from gitprism.gui.diff_format import MSG_BINARY, LineKind, Segment, build_segments

ALL_FILES_LABEL = "Todos os arquivos"
MAX_LISTED_FILES = 2000
ALL_MODE_MAX_CHANGES = 5000
MSG_NO_FILES = "Commit sem alterações de arquivos"
MSG_SELECT_COMMIT_FILES = "Selecione um commit para ver os arquivos"
MSG_MERGE = "Merge: diferenças em relação ao primeiro pai"
MSG_LOADING_FILES = "Carregando…"
MSG_LAST_FILE = "Último arquivo"
MSG_FIRST_FILE = "Primeiro arquivo"

STATUS_NAMES = {
    "A": "Adicionado",
    "M": "Modificado",
    "D": "Removido",
    "R": "Renomeado",
    "T": "Tipo alterado",
}


def escape_text(text: str) -> str:
    """Show control characters visibly (`\\\\n`, `\\\\x1b`...)."""
    out: list[str] = []
    for ch in text:
        if ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        elif ch.isprintable():
            out.append(ch)
        else:
            out.append(f"\\x{ord(ch):02x}" if ord(ch) < 256 else f"\\u{ord(ch):04x}")
    return "".join(out)


def stat_label(stat: FileStat) -> str:
    """Displayed path; renames show as `source → destination`."""
    if stat.orig_path is not None:
        return f"{escape_text(stat.orig_path)} → {escape_text(stat.path)}"
    return escape_text(stat.path)


def count_texts(stat: FileStat) -> tuple[str, str]:
    """Texts of the `+` and `−` columns; binary shows `bin`."""
    if stat.binary:
        return ("bin", "bin")
    return (f"+{stat.additions}", f"−{stat.deletions}")


def total_changes(files: list[FileStat]) -> tuple[int, int]:
    return (sum(f.additions for f in files), sum(f.deletions for f in files))


def all_files_text(files: list[FileStat]) -> str:
    return f"{ALL_FILES_LABEL} ({len(files)})"


def file_header_text(stat: FileStat) -> str:
    """Per-file header in `All` mode: `── [M] path  +12 −3 ──`."""
    plus, minus = count_texts(stat)
    return f"── [{stat.status}] {stat_label(stat)}  {plus} {minus} ──"


def default_selection(files: list[FileStat], keep_path: str | None) -> int:
    """Initial row: 0 = All, n = n-th file (1 to N)."""
    if keep_path is not None:
        for index, stat in enumerate(files, start=1):
            if stat.path == keep_path:
                return index
    plus, minus = total_changes(files)
    if files and plus + minus > ALL_MODE_MAX_CHANGES:
        return 1
    return 0


def split_sections(text: str) -> list[str]:
    """Split the diff into per-file sections (`diff --git ` lines at column 0)."""
    sections: list[list[str]] = []
    for line in text.splitlines(keepends=True):
        if line.startswith("diff --git "):
            sections.append([])
        if sections:
            sections[-1].append(line)
    return ["".join(lines) for lines in sections]


def build_all_segments(files: list[FileStat], result: DiffResult) -> list[Segment]:
    """Full diff with a highlighted header before each file's section."""
    if not files:
        return [Segment(MSG_NO_FILES + "\n", LineKind.INFO)]
    sections = split_sections(result.text)
    segments: list[Segment] = []
    for index, section in enumerate(sections):
        if index:
            segments.append(Segment("\n", LineKind.CONTEXT))
        if index < len(files):
            segments.append(Segment(file_header_text(files[index]) + "\n", LineKind.FILE_HEADER))
        part = build_diff_result(section)
        if part.binary:
            segments.append(Segment(MSG_BINARY + "\n", LineKind.INFO))
        else:
            segments.extend(build_segments(part))
    hidden = len(files) - len(sections)
    if result.omitted_lines:
        notice = f"\nDiff truncado ({result.omitted_lines} linhas omitidas)\n"
        if hidden > 0:
            notice += f"{hidden} arquivo(s) não exibido(s): selecione-os na lista\n"
        segments.append(Segment(notice, LineKind.WARNING))
    return segments


def nav_text(position: int | None, total: int) -> str:
    """Navigation counter: `3 de 12` (or `12 arquivos` in All mode)."""
    if position:
        return f"{position} de {total}"
    return f"{total} arquivo" if total == 1 else f"{total} arquivos"


class ViewMode(Enum):
    """What the History tab shows for a single file of the commit."""

    DIFF = "diff"
    NEW = "new"
    OLD = "old"


VIEW_LABELS = {ViewMode.DIFF: "Diff", ViewMode.NEW: "Versão nova", ViewMode.OLD: "Versão antiga"}
VIEW_TIPS = {
    ViewMode.DIFF: "Só as diferenças que este commit fez no arquivo",
    ViewMode.NEW: "O arquivo inteiro como ficou depois deste commit",
    ViewMode.OLD: "O arquivo inteiro como estava antes deste commit",
}
MSG_NO_NEW = "O arquivo foi excluído neste commit: não há versão nova."
MSG_NO_OLD = "O arquivo foi criado neste commit: não há versão antiga."
MSG_VIEW_ALL = "Escolha um arquivo para ver a versão nova ou antiga"
MSG_FILE_BINARY = "Arquivo binário: não há texto para mostrar."
MSG_FILE_TRUNCATED = "Arquivo grande: mostrando só o início."
MSG_LOADING_FILE = "Carregando arquivo…"


@dataclass(frozen=True)
class VersionTarget:
    """Which blob to show: `revision:path`, or why there is none (`missing`)."""

    revision: str | None
    path: str
    title: str
    missing: str = ""


def version_target(
    commit_hash: str, parents: tuple[str, ...], stat: FileStat, mode: ViewMode
) -> VersionTarget:
    """New = the file in the commit; old = the file in the first parent (source path if renamed)."""
    if mode is ViewMode.NEW:
        if stat.status == "D":
            return VersionTarget(None, stat.path, "", MSG_NO_NEW)
        title = f"── {stat.path} · versão nova ({commit_hash[:7]}) ──"
        return VersionTarget(commit_hash, stat.path, title)
    path = stat.orig_path or stat.path
    if stat.status == "A" or not parents:
        return VersionTarget(None, path, "", MSG_NO_OLD)
    parent = parents[0]
    title = f"── {path} · versão antiga ({parent[:7]}, antes deste commit) ──"
    return VersionTarget(parent, path, title)
