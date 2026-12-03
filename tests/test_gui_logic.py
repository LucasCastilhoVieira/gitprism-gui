"""Pure GUI logic (no widgets)."""

from __future__ import annotations

from pathlib import Path

from gitprism.git.errors import GitCommandError
from gitprism.git.models import DiffResult, StatusSnapshot
from gitprism.gui.diff_format import (
    MAX_LINE_CHARS,
    LineKind,
    build_segments,
    classify_line,
    limit_line,
)
from gitprism.gui.state import (
    Paginator,
    branch_label,
    commit_block_reason,
    error_text,
    history_footer,
    summarize_output,
    upstream_text,
    window_title,
)


def test_classify_line() -> None:
    assert classify_line("+a") is LineKind.ADDED
    assert classify_line("-a") is LineKind.REMOVED
    assert classify_line("@@ -1 +1 @@") is LineKind.HUNK
    assert classify_line("+++ b/x") is LineKind.HEADER
    assert classify_line("--- a/x") is LineKind.HEADER
    assert classify_line("diff --git a b") is LineKind.HEADER
    assert classify_line(" ctx") is LineKind.CONTEXT


def test_segments_messages_and_truncation() -> None:
    assert "binário" in build_segments(DiffResult("", binary=True))[0].text
    assert "Sem diferenças" in build_segments(DiffResult("  \n"))[0].text
    segs = build_segments(DiffResult("+a\n+b\n-c\n", omitted_lines=7))
    assert [s.kind for s in segs] == [LineKind.ADDED, LineKind.REMOVED, LineKind.WARNING]
    assert "Diff truncado (7 linhas omitidas)" in segs[-1].text
    assert segs[0].text == "+a\n+b\n"


def test_long_line_cut_and_markup_kept() -> None:
    line = "+" + "x" * (MAX_LINE_CHARS + 100)
    cut = limit_line(line)
    assert cut.endswith("… (linha truncada)") and len(cut) < len(line)
    segs = build_segments(DiffResult("+<b>x</b> [bold]&amp;\n"))
    assert segs[0].text == "+<b>x</b> [bold]&amp;\n"


def _snap(**kw: object) -> StatusSnapshot:
    base: dict[str, object] = {
        "branch": "main",
        "detached": False,
        "head_short": None,
        "upstream": "origin/main",
        "ahead": 2,
        "behind": 1,
        "has_commits": True,
        "changes": (),
    }
    base.update(kw)
    return StatusSnapshot(**base)  # type: ignore[arg-type]


def test_state_texts() -> None:
    assert window_title(Path("/x/repo"), _snap()) == "gitprism — repo [main]"
    detached = _snap(detached=True, head_short="abc1234")
    assert "HEAD desanexado @ abc1234" in window_title(Path("/x/repo"), detached)
    assert window_title(Path("/x/repo"), None) == "gitprism — repo"
    assert branch_label(_snap()) == "⎇ main"
    assert branch_label(detached) == "HEAD desanexado @ abc1234"
    assert upstream_text(_snap()) == "origin/main  ↑2 ↓1"
    assert upstream_text(_snap(upstream=None)) == "sem upstream"
    assert upstream_text(None) == ""


def test_commit_block_reason_priority() -> None:
    assert commit_block_reason(0, "") == "Nada staged para commitar"
    assert commit_block_reason(1, "  ") == "A mensagem de commit é obrigatória"
    assert commit_block_reason(1, "x") is None


def test_misc_helpers() -> None:
    assert summarize_output("\n\n  ok  \nresto") == "ok"
    assert len(summarize_output("a" * 500)) == 200
    assert error_text(GitCommandError("falhou")) == "falhou"
    assert error_text(ValueError("x")) == "ValueError: x"
    assert history_footer(0, True) == "Nenhum commit ainda"
    assert history_footer(250, True) == "250 commits (fim do histórico)"
    assert history_footer(200, False) == "200 commits carregados"


def test_paginator_250() -> None:
    p = Paginator(200)
    p.begin_reload()
    assert p.begin_next() is None
    p.finish(200)
    assert not p.end_reached
    assert p.begin_next() == 200
    assert p.begin_next() is None
    p.finish(50)
    assert p.end_reached and p.loaded == 250
    assert p.begin_next() is None


def test_paginator_exact_200_and_fail() -> None:
    p = Paginator(200)
    p.begin_reload()
    p.finish(200)
    assert p.begin_next() == 200
    p.fail()
    assert p.begin_next() == 200
    p.finish(0)
    assert p.end_reached
