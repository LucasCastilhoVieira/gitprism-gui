"""Presentation rules with no Qt dependency (pure and testable)."""

from __future__ import annotations

from pathlib import Path

from gitprism.git.errors import GitPrismError
from gitprism.git.models import StatusSnapshot

TAB_CHANGES = 0
TAB_HISTORY = 1
TAB_ISSUES = 2
TAB_REPOS = 3
TAB_GRAPH = 4
MAX_STATUS_OUTPUT_CHARS = 200
SUBJECT_LIMIT = 72
MSG_NOTHING_STAGED = "Nada staged para commitar"
MSG_MESSAGE_REQUIRED = "A mensagem de commit é obrigatória"


def window_title(root: Path, snapshot: StatusSnapshot | None) -> str:
    """Window title: `gitprism — <folder> [<branch>]`."""
    base = f"gitprism — {root.name}"
    if snapshot is None:
        return base
    if snapshot.detached:
        return f"{base} [HEAD desanexado @ {snapshot.head_short or '?'}]"
    return f"{base} [{snapshot.branch or '?'}]"


def branch_label(snapshot: StatusSnapshot | None) -> str:
    """Text of the branch selector button."""
    if snapshot is None:
        return "⎇ …"
    if snapshot.detached:
        return f"HEAD desanexado @ {snapshot.head_short or '?'}"
    return f"⎇ {snapshot.branch or '?'}"


def upstream_text(snapshot: StatusSnapshot | None) -> str:
    """Upstream and ahead/behind commit counters."""
    if snapshot is None:
        return ""
    if snapshot.upstream is None:
        return "sem upstream"
    return f"{snapshot.upstream}  ↑{snapshot.ahead} ↓{snapshot.behind}"


def commit_block_reason(staged_count: int, message: str) -> str | None:
    """Why the commit is blocked (nothing staged takes priority)."""
    if staged_count == 0:
        return MSG_NOTHING_STAGED
    if not message.strip():
        return MSG_MESSAGE_REQUIRED
    return None


def subject_length(message: str) -> int:
    """Characters of the first line (the commit subject)."""
    return len(message.split("\n", 1)[0].rstrip("\r"))


def subject_counter_text(message: str) -> str:
    """`Assunto: 23/72`, with a warning mark above the usual limit."""
    length = subject_length(message)
    warn = " ⚠ longo demais" if length > SUBJECT_LIMIT else ""
    return f"Assunto: {length}/{SUBJECT_LIMIT}{warn}"


def staged_summary(count: int) -> str:
    if count == 0:
        return "Nada em stage"
    return f"{count} arquivo em stage" if count == 1 else f"{count} arquivos em stage"


def summarize_output(text: str) -> str:
    """First non-empty line of git's output, capped at 200 characters."""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped[:MAX_STATUS_OUTPUT_CHARS]
    return ""


def error_text(exc: BaseException) -> str:
    """Error message suitable for the user."""
    if isinstance(exc, GitPrismError):
        return exc.message
    return f"{type(exc).__name__}: {exc}"


def history_footer(loaded: int, end_reached: bool, *, filtered: bool = False) -> str:
    """Footer of the History tab."""
    if filtered:
        suffix = " (fim)" if end_reached else ""
        noun = "commit encontrado" if loaded == 1 else "commits encontrados"
        return f"{loaded} {noun}{suffix}"
    if loaded == 0 and end_reached:
        return "Nenhum commit ainda"
    if end_reached:
        return f"{loaded} commits (fim do histórico)"
    return f"{loaded} commits carregados"


class Paginator:
    """History pagination state (pages of `page_size` commits)."""

    def __init__(self, page_size: int) -> None:
        self.page_size = page_size
        self.loaded = 0
        self.end_reached = False
        self.loading = False

    def begin_reload(self) -> None:
        """Restart from the beginning; drops any previous load."""
        self.loaded = 0
        self.end_reached = False
        self.loading = True

    def begin_next(self) -> int | None:
        """Return the `skip` of the next page, or None if nothing should load."""
        if self.loading or self.end_reached:
            return None
        self.loading = True
        return self.loaded

    def finish(self, count: int) -> None:
        self.loaded += count
        self.loading = False
        if count < self.page_size:
            self.end_reached = True

    def fail(self) -> None:
        self.loading = False
