"""Stage/unstage a hunk or some lines (real repositories)."""

from __future__ import annotations

from itertools import combinations
from pathlib import Path

import pytest

from gitprism.git.models import FileChange, Group
from gitprism.git.patching import (
    PatchError,
    PatchService,
    build_patch,
    parse_file_diff,
)
from gitprism.git.runner import GitRunner
from tests.conftest import GIT, git

ORIGINAL = "".join(f"linha {n}\n" for n in range(1, 31))


def service_for(repo: Path) -> PatchService:
    return PatchService(GitRunner(GIT, repo))


def unstaged(path: str = "f.txt") -> FileChange:
    return FileChange(path, " M", Group.UNSTAGED)


def staged(path: str = "f.txt") -> FileChange:
    return FileChange(path, "M ", Group.STAGED)


@pytest.fixture
def three_hunks(committed_repo: Path) -> Path:
    (committed_repo / "f.txt").write_text(ORIGINAL)
    git(committed_repo, "add", "f.txt")
    git(committed_repo, "commit", "-q", "-m", "f")
    lines = ORIGINAL.splitlines(keepends=True)
    lines[1] = "linha 2 MUDOU\n"
    lines[14] = "linha 15 MUDOU\n"
    lines[27] = "linha 28 MUDOU\n"
    (committed_repo / "f.txt").write_text("".join(lines))
    return committed_repo


def index_text(repo: Path, path: str = "f.txt") -> str:
    return git(repo, "show", f":{path}")


def test_parse_file_diff(three_hunks: Path) -> None:
    service = service_for(three_hunks)
    text = service.read_diff(unstaged())
    diff = parse_file_diff(text)
    assert len(diff.hunks) == 3 and diff.header[0].startswith("diff --git")
    lines = text.split("\n")
    for hunk in diff.hunks:
        assert lines[hunk.first].startswith("@@")
        assert len(hunk.change_indexes()) == 2  # one removal and one addition
        assert diff.hunk_at(hunk.first) == diff.hunks.index(hunk)
        assert diff.hunk_at(hunk.end - 1) == diff.hunks.index(hunk)
    assert diff.hunk_at(0) is None and diff.hunk_at(len(lines) + 5) is None


def test_stage_only_the_chosen_hunk(three_hunks: Path) -> None:
    service = service_for(three_hunks)
    text = service.read_diff(unstaged())
    diff = parse_file_diff(text)
    service.apply(unstaged(), text, 1)
    staged_text = index_text(three_hunks)
    assert "linha 15 MUDOU" in staged_text
    assert "linha 2 MUDOU" not in staged_text and "linha 28 MUDOU" not in staged_text
    work = (three_hunks / "f.txt").read_text()
    assert "linha 2 MUDOU" in work and "linha 28 MUDOU" in work  # worktree untouched
    rest = parse_file_diff(service.read_diff(unstaged()))
    assert len(rest.hunks) == 2 and len(diff.hunks) == 3


def test_staging_every_hunk_one_by_one_matches_the_worktree(three_hunks: Path) -> None:
    service = service_for(three_hunks)
    for _ in range(3):
        text = service.read_diff(unstaged())
        service.apply(unstaged(), text, 0)
    assert index_text(three_hunks) == (three_hunks / "f.txt").read_text()
    assert git(three_hunks, "diff", "--stat").strip() == ""


def test_unstage_one_hunk_of_a_staged_file(three_hunks: Path) -> None:
    git(three_hunks, "add", "f.txt")
    service = service_for(three_hunks)
    text = service.read_diff(staged())
    service.apply(staged(), text, 0)
    now = index_text(three_hunks)
    assert "linha 2 MUDOU" not in now
    assert "linha 15 MUDOU" in now and "linha 28 MUDOU" in now
    assert "linha 2 MUDOU" in (three_hunks / "f.txt").read_text()


def test_stage_part_of_an_added_block(committed_repo: Path) -> None:
    (committed_repo / "g.txt").write_text("a\nb\nc\n")
    git(committed_repo, "add", "g.txt")
    git(committed_repo, "commit", "-q", "-m", "g")
    (committed_repo / "g.txt").write_text("a\nNOVA 1\nNOVA 2\nNOVA 3\nb\nc\n")
    service = service_for(committed_repo)
    change = unstaged("g.txt")
    text = service.read_diff(change)
    diff = parse_file_diff(text)
    first, second, third = diff.hunks[0].change_indexes()
    service.apply(change, text, 0, {first, third})
    assert index_text(committed_repo, "g.txt") == "a\nNOVA 1\nNOVA 3\nb\nc\n"
    remaining = service.read_diff(change)
    assert "+NOVA 2" in remaining and "+NOVA 1" not in remaining
    assert second > first


def test_stage_only_the_removal_of_a_replaced_line(committed_repo: Path) -> None:
    (committed_repo / "g.txt").write_text("a\nvelha\nc\n")
    git(committed_repo, "add", "g.txt")
    git(committed_repo, "commit", "-q", "-m", "g")
    (committed_repo / "g.txt").write_text("a\nnova\nc\n")
    service = service_for(committed_repo)
    change = unstaged("g.txt")
    text = service.read_diff(change)
    removed, added = parse_file_diff(text).hunks[0].change_indexes()
    service.apply(change, text, 0, {removed})
    assert index_text(committed_repo, "g.txt") == "a\nc\n"
    # the other half is still pending
    service.apply(change, service.read_diff(change), 0, None)
    assert index_text(committed_repo, "g.txt") == "a\nnova\nc\n"
    assert added > removed


def test_stage_only_the_new_line_of_a_replacement(committed_repo: Path) -> None:
    (committed_repo / "g.txt").write_text("a\nvelha\nc\n")
    git(committed_repo, "add", "g.txt")
    git(committed_repo, "commit", "-q", "-m", "g")
    (committed_repo / "g.txt").write_text("a\nnova\nc\n")
    service = service_for(committed_repo)
    change = unstaged("g.txt")
    text = service.read_diff(change)
    _removed, added = parse_file_diff(text).hunks[0].change_indexes()
    service.apply(change, text, 0, {added})
    assert index_text(committed_repo, "g.txt") == "a\nvelha\nnova\nc\n"


def test_unstage_some_lines(three_hunks: Path) -> None:
    git(three_hunks, "add", "f.txt")
    service = service_for(three_hunks)
    text = service.read_diff(staged())
    removed, added = parse_file_diff(text).hunks[1].change_indexes()
    service.apply(staged(), text, 1, {added})  # take the new "linha 15 MUDOU" out of the index
    now = index_text(three_hunks).splitlines()
    assert "linha 15 MUDOU" not in now and "linha 15" not in now  # the removal stays staged
    assert "linha 2 MUDOU" in now and "linha 28 MUDOU" in now
    assert removed < added


def test_every_subset_of_lines_round_trips(committed_repo: Path) -> None:
    (committed_repo / "g.txt").write_text("a\nb\nc\nd\n")
    git(committed_repo, "add", "g.txt")
    git(committed_repo, "commit", "-q", "-m", "g")
    target = "a\nB\nC\nX\nd\n"
    change = unstaged("g.txt")
    probe = service_for(committed_repo)
    (committed_repo / "g.txt").write_text(target)
    indexes = parse_file_diff(probe.read_diff(change)).hunks[0].change_indexes()
    for size in range(1, len(indexes) + 1):
        for subset in combinations(indexes, size):
            git(committed_repo, "reset", "-q", "--", "g.txt")
            service = service_for(committed_repo)
            service.apply(change, service.read_diff(change), 0, set(subset))
            while True:
                text = service.read_diff(change)
                if not text.strip():
                    break
                service.apply(change, text, 0, None)
            assert index_text(committed_repo, "g.txt") == target, subset
            git(committed_repo, "reset", "-q", "--", "g.txt")


def test_unstage_subsets_keep_the_rest_staged(committed_repo: Path) -> None:
    (committed_repo / "g.txt").write_text("a\nb\nc\nd\n")
    git(committed_repo, "add", "g.txt")
    git(committed_repo, "commit", "-q", "-m", "g")
    target = "a\nB\nC\nX\nd\n"
    (committed_repo / "g.txt").write_text(target)
    git(committed_repo, "add", "g.txt")
    probe = service_for(committed_repo)
    indexes = parse_file_diff(probe.read_diff(staged("g.txt"))).hunks[0].change_indexes()
    for size in range(1, len(indexes)):
        for subset in combinations(indexes, size):
            git(committed_repo, "add", "g.txt")
            service = service_for(committed_repo)
            service.apply(staged("g.txt"), service.read_diff(staged("g.txt")), 0, set(subset))
            assert (committed_repo / "g.txt").read_text() == target  # never touched
            # unstaging everything that is left must give back HEAD
            while True:
                text = service.read_diff(staged("g.txt"))
                if not text.strip():
                    break
                service.apply(staged("g.txt"), text, 0, None)
            assert index_text(committed_repo, "g.txt") == "a\nb\nc\nd\n", subset


def test_file_without_trailing_newline(committed_repo: Path) -> None:
    (committed_repo / "h.txt").write_text("um\ndois")
    git(committed_repo, "add", "h.txt")
    git(committed_repo, "commit", "-q", "-m", "h")
    (committed_repo / "h.txt").write_text("um\ndois\ntres")
    service = service_for(committed_repo)
    change = unstaged("h.txt")
    service.apply(change, service.read_diff(change), 0, None)
    assert index_text(committed_repo, "h.txt") == "um\ndois\ntres"


def test_new_staged_file_can_be_partly_unstaged(committed_repo: Path) -> None:
    (committed_repo / "n.txt").write_text("1\n2\n3\n")
    git(committed_repo, "add", "n.txt")
    service = service_for(committed_repo)
    change = staged("n.txt")
    text = service.read_diff(change)
    first, _second, third = parse_file_diff(text).hunks[0].change_indexes()
    service.apply(change, text, 0, {first, third})
    assert index_text(committed_repo, "n.txt") == "2\n"


def test_stale_diff_is_refused_and_changes_nothing(three_hunks: Path) -> None:
    service = service_for(three_hunks)
    shown = service.read_diff(unstaged())
    (three_hunks / "f.txt").write_text((three_hunks / "f.txt").read_text() + "mais\n")
    before = index_text(three_hunks)
    with pytest.raises(PatchError, match="mudou"):
        service.apply(unstaged(), shown, 0)
    assert index_text(three_hunks) == before


def test_refusals(committed_repo: Path) -> None:
    service = service_for(committed_repo)
    with pytest.raises(PatchError, match="modificados"):
        service.read_diff(FileChange("a.txt", "??", Group.UNTRACKED))
    with pytest.raises(PatchError, match="renomeado"):
        service.read_diff(FileChange("b.txt", "R ", Group.STAGED, "a.txt"))
    (committed_repo / "bin.dat").write_bytes(b"\x00\x01\x02")
    git(committed_repo, "add", "bin.dat")
    git(committed_repo, "commit", "-q", "-m", "bin")
    (committed_repo / "bin.dat").write_bytes(b"\x00\x01\x03")
    text = service.read_diff(unstaged("bin.dat"))
    with pytest.raises(PatchError, match="binário"):
        parse_file_diff(text)
    with pytest.raises(PatchError, match="trechos"):
        parse_file_diff("diff --git a/x b/x\nindex 1..2 100644\n")


def test_selection_without_changed_lines_is_refused(three_hunks: Path) -> None:
    service = service_for(three_hunks)
    text = service.read_diff(unstaged())
    diff = parse_file_diff(text)
    with pytest.raises(PatchError, match="linha"):
        service.apply(unstaged(), text, 0, {diff.hunks[0].first})  # only the @@ line
    with pytest.raises(PatchError, match="linha"):
        service.apply(unstaged(), text, 0, set())
    with pytest.raises(PatchError, match="trecho"):
        service.apply(unstaged(), text, 9, None)
    assert index_text(three_hunks) == ORIGINAL


def test_build_patch_whole_hunk_is_the_original_text(three_hunks: Path) -> None:
    text = service_for(three_hunks).read_diff(unstaged())
    diff = parse_file_diff(text)
    patch = build_patch(diff, 2)
    assert patch.startswith("diff --git") and patch.endswith("\n")
    hunk = diff.hunks[2]
    assert "\n".join(hunk.lines) in patch
    assert not any(line.startswith("\\") for line in patch.splitlines())


def test_file_with_spaces_and_accents(committed_repo: Path) -> None:
    name = "pasta com espaço/ação.txt"
    (committed_repo / "pasta com espaço").mkdir()
    (committed_repo / name).write_text("a\nb\nc\n")
    git(committed_repo, "add", name)
    git(committed_repo, "commit", "-q", "-m", "x")
    (committed_repo / name).write_text("a\nB\nc\n")
    service = service_for(committed_repo)
    change = unstaged(name)
    service.apply(change, service.read_diff(change), 0, None)
    assert index_text(committed_repo, name) == "a\nB\nc\n"
