"""Git layer: conflict parsing and resolution."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from gitprism.git.conflicts import (
    Choice,
    ConflictError,
    ConflictService,
    Hunk,
    parse_conflicts,
    render,
)
from gitprism.git.service import GitService
from tests.conftest import git

SAMPLE = (
    "antes\n<<<<<<< HEAD\nminha\n=======\ndela\n>>>>>>> topo\nmeio\n"
    "<<<<<<< HEAD\na\n||||||| base\nb\n=======\nc\n>>>>>>> topo\nfim\n"
)


def test_parse_two_hunks_with_diff3() -> None:
    parts = parse_conflicts(SAMPLE)
    hunks = [p for p in parts if isinstance(p, Hunk)]
    assert [p for p in parts if isinstance(p, str)] == ["antes\n", "meio\n", "fim\n"]
    assert hunks[0] == Hunk(("minha\n",), ("dela\n",), None, "HEAD", "topo")
    assert hunks[1].base == ("b\n",) and hunks[1].ours == ("a\n",) and hunks[1].theirs == ("c\n",)


@pytest.mark.parametrize(
    ("choice", "expected"),
    [
        (Choice.OURS, "antes\nminha\nmeio\na\nfim\n"),
        (Choice.THEIRS, "antes\ndela\nmeio\nc\nfim\n"),
        (Choice.BOTH, "antes\nminha\ndela\nmeio\na\nc\nfim\n"),
        (Choice.BOTH_REVERSED, "antes\ndela\nminha\nmeio\nc\na\nfim\n"),
    ],
)
def test_render_choices(choice: Choice, expected: str) -> None:
    assert render(parse_conflicts(SAMPLE), [choice, choice]) == expected


def test_render_manual_text_and_count_check() -> None:
    parts = parse_conflicts(SAMPLE)
    assert render(parts, ["X\n", Choice.OURS]) == "antes\nX\nmeio\na\nfim\n"
    with pytest.raises(ConflictError):
        render(parts, [Choice.OURS])


def test_both_adds_missing_newline_between_blocks() -> None:
    text = "<<<<<<< HEAD\num\n=======\ndois\n>>>>>>> t"
    assert render(parse_conflicts(text), [Choice.BOTH]) == "um\ndois\n"


def test_crlf_is_preserved() -> None:
    text = "<<<<<<< HEAD\r\num\r\n=======\r\ndois\r\n>>>>>>> t\r\nfim\r\n"
    assert render(parse_conflicts(text), [Choice.THEIRS]) == "dois\r\nfim\r\n"


def test_unclosed_marker_is_rejected() -> None:
    with pytest.raises(ConflictError):
        parse_conflicts("<<<<<<< HEAD\num\n=======\ndois\n")


def test_lookalike_lines_are_plain_text() -> None:
    text = "<<<<<<<<< nao\n========== x\n"
    assert parse_conflicts(text) == (text,)


def make_conflict(repo: Path, name: str = "a.txt") -> None:
    (repo / name).write_text("base\n")
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "switch", "-q", "-c", "topo")
    (repo / name).write_text("topo\n")
    git(repo, "commit", "-q", "-am", "topo")
    git(repo, "switch", "-q", "main")
    (repo / name).write_text("main\n")
    git(repo, "commit", "-q", "-am", "main")
    subprocess.run(["git", "merge", "topo"], cwd=repo, capture_output=True, check=False)


def test_load_and_resolve_stages_file(repo: Path, service: GitService) -> None:
    make_conflict(repo)
    conflicts = ConflictService(service.runner)
    assert conflicts.unmerged_paths() == ["a.txt"]
    loaded = conflicts.load("a.txt")
    assert loaded.hunks[0].ours == ("main\n",) and loaded.hunks[0].theirs_label == "topo"
    conflicts.resolve(loaded, [Choice.BOTH])
    assert (repo / "a.txt").read_text() == "main\ntopo\n"
    assert conflicts.unmerged_paths() == []
    assert git(repo, "diff", "--cached", "--name-only").strip() == "a.txt"


def test_resolve_refuses_when_file_changed_meanwhile(repo: Path, service: GitService) -> None:
    make_conflict(repo)
    conflicts = ConflictService(service.runner)
    loaded = conflicts.load("a.txt")
    (repo / "a.txt").write_text((repo / "a.txt").read_text() + "extra\n")
    with pytest.raises(ConflictError):
        conflicts.resolve(loaded, [Choice.OURS])
    assert conflicts.unmerged_paths() == ["a.txt"]


def test_only_unmerged_files_are_accepted(repo: Path, service: GitService) -> None:
    make_conflict(repo)
    (repo / "outro.txt").write_text("x\n")
    conflicts = ConflictService(service.runner)
    for bad in ("outro.txt", "../fora.txt", "nao-existe"):
        with pytest.raises(ConflictError):
            conflicts.load(bad)


def test_take_side_and_delete(repo: Path, service: GitService) -> None:
    make_conflict(repo)
    conflicts = ConflictService(service.runner)
    conflicts.take_side("a.txt", theirs=True)
    assert (repo / "a.txt").read_text() == "topo\n" and conflicts.unmerged_paths() == []

    other = repo.parent / "r2"
    other.mkdir()
    from tests.conftest import init_repo

    init_repo(other)
    make_conflict(other, "b.txt")
    second = ConflictService(service.runner.with_cwd(other))
    second.delete("b.txt")
    assert not (other / "b.txt").exists() and second.unmerged_paths() == []


def test_resolve_keeps_file_mode(repo: Path, service: GitService) -> None:
    make_conflict(repo)
    (repo / "a.txt").chmod(0o755)
    conflicts = ConflictService(service.runner)
    conflicts.resolve(conflicts.load("a.txt"), [Choice.OURS])
    assert (repo / "a.txt").stat().st_mode & 0o777 == 0o755


def test_binary_conflict_is_rejected(repo: Path, service: GitService) -> None:
    make_conflict(repo)
    (repo / "a.txt").write_bytes(b"\0<<<<<<< x\n")
    with pytest.raises(ConflictError):
        ConflictService(service.runner).load("a.txt")
