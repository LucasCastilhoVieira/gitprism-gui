"""Guided bisect service (real repositories)."""

from __future__ import annotations

from pathlib import Path

import pytest

from gitprism.git.bisect import (
    BisectError,
    BisectService,
    Verdict,
    parse_bisect_log,
    parse_bisect_vars,
)
from gitprism.git.runner import GitRunner
from tests.conftest import GIT, commit_file, git, init_repo


def bisect_for(repo: Path) -> BisectService:
    return BisectService(GitRunner(GIT, repo))


@pytest.fixture
def history(committed_repo: Path) -> Path:
    """`inicial`, then c1..c7; the bug (file `bug.txt`) appears in c5."""
    for number in range(1, 8):
        if number == 5:
            commit_file(committed_repo, "bug.txt", "bug\n")
        else:
            commit_file(committed_repo, f"c{number}.txt")
    return committed_repo


def run_to_the_end(service: BisectService, repo: Path) -> int:
    """Answer each step by looking for the bug file; returns the number of answers."""
    answers = 0
    state = service.state()
    while not state.finished:
        verdict = Verdict.BAD if (repo / "bug.txt").exists() else Verdict.GOOD
        state = service.mark(verdict)
        answers += 1
        assert answers < 10
    return answers


def test_full_session_finds_the_first_bad_commit(history: Path) -> None:
    service = bisect_for(history)
    assert not service.state().active
    bad = git(history, "rev-parse", "HEAD").strip()
    good = git(history, "rev-parse", "HEAD~7").strip()
    first = service.start(bad, good)
    assert first.active and not first.finished and first.original == "main"
    assert first.current is not None and first.remaining is not None and first.steps is not None
    assert [m.verdict for m in first.marks] == [Verdict.BAD, Verdict.GOOD]
    assert git(history, "branch", "--show-current").strip() == ""  # detached while bisecting
    run_to_the_end(service, history)
    final = service.state()
    assert final.first_bad is not None and final.first_bad.subject == "add bug.txt"
    assert final.remaining is None
    with pytest.raises(BisectError, match="terminou"):
        service.mark(Verdict.GOOD)
    after = service.reset()
    assert not after.active
    assert git(history, "branch", "--show-current").strip() == "main"
    assert git(history, "status", "--porcelain") == ""


def test_start_accepts_branch_and_tag_names(history: Path) -> None:
    git(history, "tag", "v1", "HEAD~7")
    state = bisect_for(history).start("main", "v1")
    assert state.active and state.marks[0].verdict is Verdict.BAD


def test_skip_moves_on_without_ending(history: Path) -> None:
    service = bisect_for(history)
    service.start("HEAD", "HEAD~7")
    before = service.state().current
    after = service.mark(Verdict.SKIP)
    assert after.marks[-1].verdict is Verdict.SKIP
    assert after.current != before and not after.finished


def test_reset_returns_to_the_original_branch(history: Path) -> None:
    git(history, "switch", "-q", "-c", "outra")
    service = bisect_for(history)
    service.start("HEAD", "HEAD~7")
    service.mark(Verdict.GOOD)
    service.reset()
    assert git(history, "branch", "--show-current").strip() == "outra"
    assert not service.is_active()


def test_start_validations(history: Path, tmp_path: Path) -> None:
    service = bisect_for(history)
    with pytest.raises(BisectError, match="diferentes"):
        service.start("HEAD", "HEAD")
    with pytest.raises(BisectError, match="mais antigo"):
        service.start("HEAD~3", "HEAD")
    for ref in ("", "--output=x", "nao-existe", "HEAD~99", "a\nb"):
        with pytest.raises(BisectError, match="inválida"):
            service.start(ref, "HEAD~1")
    assert not service.is_active()
    assert bisect_for(init_repo(tmp_path / "vazio")).block_reason() == (
        "O repositório ainda não tem commits."
    )


def test_start_refuses_dirty_tree_and_second_session(history: Path) -> None:
    service = bisect_for(history)
    (history / "a.txt").write_text("sujo\n")
    with pytest.raises(BisectError, match="não commitadas"):
        service.start("HEAD", "HEAD~7")
    git(history, "checkout", "-q", "--", "a.txt")
    (history / "novo.txt").write_text("n\n")  # untracked files do not matter
    service.start("HEAD", "HEAD~7")
    with pytest.raises(BisectError, match="em andamento"):
        service.start("HEAD", "HEAD~7")


def test_mark_and_reset_need_an_active_session(history: Path) -> None:
    service = bisect_for(history)
    with pytest.raises(BisectError, match="Nenhuma"):
        service.mark(Verdict.GOOD)
    with pytest.raises(BisectError, match="Nenhuma"):
        service.reset()


def test_state_survives_a_new_service_instance(history: Path) -> None:
    bisect_for(history).start("HEAD", "HEAD~7")
    other = bisect_for(history).state()
    assert other.active and other.current is not None and len(other.marks) == 2


def test_parsers() -> None:
    marks, first = parse_bisect_log(
        "git bisect start 'a' 'b'\n# bad: [abcdef1234] ruim aqui\n# good: [1234abcd] bom\n"
        "# skip: [99999999] pulo\n# first bad commit: [abcdef1234] ruim aqui\n"
        "# status: waiting for both good and bad commits\n"
    )
    assert [(m.verdict, m.short_hash, m.subject) for m in marks] == [
        (Verdict.BAD, "abcdef1", "ruim aqui"),
        (Verdict.GOOD, "1234abc", "bom"),
        (Verdict.SKIP, "9999999", "pulo"),
    ]
    assert first is not None and first.subject == "ruim aqui"
    assert parse_bisect_vars("bisect_rev='x'\nbisect_nr=3\nbisect_steps=2\n") == (3, 2)
    assert parse_bisect_vars("bisect_nr=-1\nbisect_steps=0\n") == (None, None)
    assert parse_bisect_vars("") == (None, None)
