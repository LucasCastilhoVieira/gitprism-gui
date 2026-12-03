"""Line counts, group staging, .gitignore rules and untracked files (real repositories)."""

from __future__ import annotations

from pathlib import Path

import pytest

from gitprism.git.changes import (
    ChangeService,
    IgnoreError,
    IgnoreMode,
    LineStat,
    count_lines,
    gitignore_pattern,
)
from gitprism.git.models import FileChange, Group
from gitprism.git.patching import PatchService
from gitprism.git.runner import GitRunner
from gitprism.git.service import GitService
from tests.conftest import GIT, commit_file, git


def changes_for(repo: Path) -> ChangeService:
    return ChangeService(GitRunner(GIT, repo))


def test_stats_for_every_group(committed_repo: Path, committed_service: GitService) -> None:
    (committed_repo / "a.txt").write_text("um\ndois\ntres\n")  # +2 unstaged
    commit_file(committed_repo, "b.txt", "1\n2\n3\n4\n")
    (committed_repo / "b.txt").write_text("1\n2\n")  # -2 staged below
    git(committed_repo, "add", "b.txt")
    (committed_repo / "novo.txt").write_text("x\ny\n")  # untracked, 2 lines
    (committed_repo / "bin.dat").write_bytes(b"\x00\x01")
    snapshot = committed_service.status()
    stats = changes_for(committed_repo).stats(snapshot.changes)
    assert stats[(Group.UNSTAGED, "a.txt")] == LineStat(2, 0)
    assert stats[(Group.STAGED, "b.txt")] == LineStat(0, 2)
    assert stats[(Group.UNTRACKED, "novo.txt")] == LineStat(2, 0)
    assert stats[(Group.UNTRACKED, "bin.dat")].binary


def test_stats_skip_huge_and_linked_untracked_files(
    committed_repo: Path, committed_service: GitService
) -> None:
    (committed_repo / "grande.txt").write_text("x\n" * 400_000)
    (committed_repo / "link.txt").symlink_to("a.txt")
    stats = changes_for(committed_repo).stats(committed_service.status().changes)
    assert (Group.UNTRACKED, "grande.txt") not in stats
    assert (Group.UNTRACKED, "link.txt") not in stats


def test_stats_of_a_repository_without_changes(committed_service: GitService) -> None:
    assert changes_for(committed_service.root).stats(committed_service.status().changes) == {}


def test_count_lines() -> None:
    assert count_lines(b"") == LineStat()
    assert count_lines(b"a\nb\n") == LineStat(2)
    assert count_lines(b"a\nb") == LineStat(2)
    assert count_lines(b"\x00abc") == LineStat(binary=True)


def test_stage_many_and_unstage_many(committed_repo: Path, committed_service: GitService) -> None:
    (committed_repo / "a.txt").write_text("mudou\n")
    (committed_repo / "x.txt").write_text("x\n")
    (committed_repo / "y.txt").write_text("y\n")
    service = changes_for(committed_repo)
    snapshot = committed_service.status()
    group = [c for c in snapshot.changes if c.group is Group.UNTRACKED]
    service.stage_many(group)
    after = committed_service.status()
    assert {c.path for c in after.staged} == {"x.txt", "y.txt"}
    assert {c.path for c in after.unstaged} == {"a.txt"}
    service.unstage_many(after.staged, has_commits=True)
    assert {c.path for c in committed_service.status().untracked} == {"x.txt", "y.txt"}
    service.stage_many([])  # nothing to do
    service.unstage_many([], has_commits=True)


def test_unstage_many_without_commits(repo: Path, service: GitService) -> None:
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "a.txt")
    changes_for(repo).unstage_many(service.status().staged, has_commits=False)
    assert [c.path for c in service.status().untracked] == ["a.txt"]


def test_untracked_files_lists_only_non_ignored(committed_repo: Path) -> None:
    (committed_repo / ".gitignore").write_text("*.log\n")
    (committed_repo / "a.log").write_text("l\n")
    (committed_repo / "pasta").mkdir()
    (committed_repo / "pasta" / "n.txt").write_text("n\n")
    (committed_repo / "z.txt").write_text("z\n")
    listed = changes_for(committed_repo).untracked_files()
    assert listed == [".gitignore", "pasta/n.txt", "z.txt"]


@pytest.mark.parametrize(
    ("path", "mode", "rule"),
    [
        ("a.txt", IgnoreMode.FILE, "/a.txt"),
        ("src/app/main.py", IgnoreMode.FILE, "/src/app/main.py"),
        ("src/app/main.py", IgnoreMode.EXTENSION, "*.py"),
        ("src/app/main.py", IgnoreMode.FOLDER, "/src/app/"),
        ("#nota.txt", IgnoreMode.FILE, "/#nota.txt"),
        ("a[1].txt", IgnoreMode.FILE, "/a\\[1\\].txt"),
        ("star*.txt", IgnoreMode.FILE, "/star\\*.txt"),
        ("termina ", IgnoreMode.FILE, "/termina\\ "),
        ("archive.tar.gz", IgnoreMode.EXTENSION, "*.gz"),
    ],
)
def test_gitignore_pattern(path: str, mode: IgnoreMode, rule: str) -> None:
    assert gitignore_pattern(path, mode) == rule


@pytest.mark.parametrize(
    ("path", "mode"),
    [
        ("Makefile", IgnoreMode.EXTENSION),
        (".env", IgnoreMode.EXTENSION),
        ("raiz.txt", IgnoreMode.FOLDER),
        ("", IgnoreMode.FILE),
        ("/abs.txt", IgnoreMode.FILE),
        ("a\nb", IgnoreMode.FILE),
    ],
)
def test_gitignore_pattern_rejects(path: str, mode: IgnoreMode) -> None:
    with pytest.raises(IgnoreError):
        gitignore_pattern(path, mode)


@pytest.mark.parametrize(
    "name",
    ["a.txt", "com espaço.txt", "#nota.txt", "!bang.txt", "a[1].txt", "star*.txt", "ação.txt"],
)
def test_ignore_file_really_makes_git_ignore_it(committed_repo: Path, name: str) -> None:
    (committed_repo / name).write_text("x\n")
    (committed_repo / "outro.txt").write_text("y\n")
    service = changes_for(committed_repo)
    rule, added = service.ignore(name, IgnoreMode.FILE)
    assert added and rule.startswith("/")
    assert service.is_ignored(name)
    assert not service.is_ignored("outro.txt")
    assert name not in service.untracked_files()


def test_ignore_extension_and_folder(committed_repo: Path) -> None:
    (committed_repo / "logs").mkdir()
    (committed_repo / "logs" / "a.log").write_text("1\n")
    (committed_repo / "logs" / "b.txt").write_text("2\n")
    (committed_repo / "c.log").write_text("3\n")
    service = changes_for(committed_repo)
    service.ignore("c.log", IgnoreMode.EXTENSION)
    assert service.is_ignored("logs/a.log") and service.is_ignored("c.log")
    service.ignore("logs/b.txt", IgnoreMode.FOLDER)
    assert service.is_ignored("logs/b.txt")
    assert (committed_repo / ".gitignore").read_text() == "*.log\n/logs/\n"


def test_ignore_is_idempotent_and_keeps_existing_content(committed_repo: Path) -> None:
    target = committed_repo / ".gitignore"
    target.write_text("build/\n# meu comentário")  # no trailing newline
    (committed_repo / "x.tmp").write_text("x\n")
    service = changes_for(committed_repo)
    assert service.ignore("x.tmp", IgnoreMode.FILE) == ("/x.tmp", True)
    assert target.read_text() == "build/\n# meu comentário\n/x.tmp\n"
    assert service.ignore("x.tmp", IgnoreMode.FILE) == ("/x.tmp", False)
    assert target.read_text().count("/x.tmp") == 1


def test_ignore_keeps_crlf_line_endings(committed_repo: Path) -> None:
    target = committed_repo / ".gitignore"
    target.write_bytes(b"build/\r\n")
    (committed_repo / "x.tmp").write_text("x\n")
    changes_for(committed_repo).ignore("x.tmp", IgnoreMode.FILE)
    assert target.read_bytes() == b"build/\r\n/x.tmp\r\n"


def test_ignore_refuses_a_gitignore_that_is_not_utf8(committed_repo: Path) -> None:
    (committed_repo / ".gitignore").write_bytes(b"\xff\xfe\x00")
    with pytest.raises(IgnoreError, match="UTF-8"):
        changes_for(committed_repo).ignore("a.txt", IgnoreMode.FILE)


def test_deleted_file_can_be_partly_staged(committed_repo: Path) -> None:
    (committed_repo / "d.txt").write_text("1\n2\n3\n")
    git(committed_repo, "add", "d.txt")
    git(committed_repo, "commit", "-q", "-m", "d")
    (committed_repo / "d.txt").unlink()
    patch = PatchService(GitRunner(GIT, committed_repo))
    change = FileChange("d.txt", " D", Group.UNSTAGED)
    text = patch.read_diff(change)
    from gitprism.git.patching import parse_file_diff

    first, _second, _third = parse_file_diff(text).hunks[0].change_indexes()
    patch.apply(change, text, 0, {first})
    assert git(committed_repo, "show", ":d.txt") == "2\n3\n"
    assert not (committed_repo / "d.txt").exists()
