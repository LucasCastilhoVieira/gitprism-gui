"""Git layer: undo last commit, blame, compare, file at commit and reflog."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from gitprism.git.errors import GitCommandError
from gitprism.git.history_tools import (
    UNCOMMITTED_HASH,
    HistoryToolError,
    HistoryTools,
    parse_blame,
    parse_reflog,
)
from gitprism.git.service import GitService
from tests.conftest import commit_file, git


def tools_for(service: GitService) -> HistoryTools:
    return HistoryTools(service.runner)


def head(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").strip()


def test_undo_keeps_changes_staged(committed_repo: Path, committed_service: GitService) -> None:
    commit_file(committed_repo, "b.txt", "dois\n")
    first = git(committed_repo, "rev-parse", "HEAD~1").strip()
    target = tools_for(committed_service).undo_last_commit()
    assert target.subject == "add b.txt"
    assert head(committed_repo) == first
    assert git(committed_repo, "diff", "--cached", "--name-only").strip() == "b.txt"
    assert (committed_repo / "b.txt").read_text() == "dois\n"


def test_undo_refuses_when_head_changed_after_confirmation(
    committed_repo: Path, committed_service: GitService
) -> None:
    commit_file(committed_repo, "b.txt")
    confirmed = head(committed_repo)
    commit_file(committed_repo, "c.txt")
    before = head(committed_repo)
    with pytest.raises(HistoryToolError):
        tools_for(committed_service).undo_last_commit(confirmed)
    assert head(committed_repo) == before


def test_undo_target_has_full_message(committed_repo: Path, committed_service: GitService) -> None:
    (committed_repo / "b.txt").write_text("x\n")
    git(committed_repo, "add", "b.txt")
    git(committed_repo, "commit", "-q", "-m", "assunto", "-m", "corpo longo")
    target = tools_for(committed_service).undo_target()
    assert target.subject == "assunto" and target.message == "assunto\n\ncorpo longo"


def test_undo_blocked_on_root_commit(committed_service: GitService) -> None:
    reason = tools_for(committed_service).undo_block_reason()
    assert reason is not None and "primeiro commit" in reason


def test_undo_blocked_without_commits(service: GitService) -> None:
    with pytest.raises(HistoryToolError):
        tools_for(service).undo_last_commit()


def test_undo_blocked_when_published(
    tracked: tuple[Path, Path], service_for: Callable[[Path], GitService]
) -> None:
    repo, _remote = tracked
    commit_file(repo, "b.txt")
    git(repo, "push", "-q")
    tools = tools_for(service_for(repo))
    reason = tools.undo_block_reason()
    assert reason is not None and "--force" in reason
    before = head(repo)
    with pytest.raises(HistoryToolError):
        tools.undo_last_commit()
    assert head(repo) == before


def test_undo_allowed_when_only_local_commit_ahead(
    tracked: tuple[Path, Path], service_for: Callable[[Path], GitService]
) -> None:
    repo, _remote = tracked
    commit_file(repo, "b.txt")
    assert tools_for(service_for(repo)).undo_block_reason() is None


def test_undo_blocked_on_merge_commit(committed_repo: Path, committed_service: GitService) -> None:
    git(committed_repo, "switch", "-q", "-c", "topo")
    commit_file(committed_repo, "t.txt")
    git(committed_repo, "switch", "-q", "main")
    commit_file(committed_repo, "m.txt")
    git(committed_repo, "merge", "-q", "--no-ff", "--no-edit", "topo")
    reason = tools_for(committed_service).undo_block_reason()
    assert reason is not None and "merge" in reason


def test_undo_blocked_during_operation(committed_repo: Path, committed_service: GitService) -> None:
    commit_file(committed_repo, "b.txt")
    git(committed_repo, "switch", "-q", "-c", "topo", "HEAD~1")
    (committed_repo / "a.txt").write_text("topo\n")
    git(committed_repo, "commit", "-q", "-am", "topo muda a")
    git(committed_repo, "switch", "-q", "main")
    (committed_repo / "a.txt").write_text("main\n")
    git(committed_repo, "commit", "-q", "-am", "main muda a")
    import subprocess

    subprocess.run(["git", "merge", "topo"], cwd=committed_repo, capture_output=True, check=False)
    reason = tools_for(committed_service).undo_block_reason()
    assert reason is not None and "andamento" in reason


def test_parse_blame_line_porcelain() -> None:
    out = (
        f"{'a' * 40} 1 1 1\nauthor Ana\nauthor-time 86400\nsummary primeiro\nfilename f\n\tlinha\n"
        f"{'b' * 40} 2 2 1\nauthor Bia\nauthor-time 172800\n"
        "summary segundo x y\nfilename f\n\tout\tra\n"
    )
    lines = parse_blame(out)
    assert [(x.number, x.author, x.date, x.summary, x.content) for x in lines] == [
        (1, "Ana", "1970-01-02", "primeiro", "linha"),
        (2, "Bia", "1970-01-03", "segundo x y", "out\tra"),
    ]


def test_blame_attributes_each_line(committed_repo: Path, committed_service: GitService) -> None:
    first = head(committed_repo)
    (committed_repo / "a.txt").write_text("um\ndois\n")
    git(committed_repo, "commit", "-q", "-am", "segunda linha")
    second = head(committed_repo)
    lines = tools_for(committed_service).blame("a.txt")
    assert [(x.number, x.full_hash, x.content, x.summary) for x in lines] == [
        (1, first, "um", "inicial"),
        (2, second, "dois", "segunda linha"),
    ]
    assert lines[0].author == "Teste" and lines[0].committed


def test_blame_marks_uncommitted_lines(committed_repo: Path, committed_service: GitService) -> None:
    (committed_repo / "a.txt").write_text("um\nnovo\n")
    lines = tools_for(committed_service).blame("a.txt")
    assert lines[1].full_hash == UNCOMMITTED_HASH and not lines[1].committed


def test_blame_at_commit(committed_repo: Path, committed_service: GitService) -> None:
    first = head(committed_repo)
    (committed_repo / "a.txt").write_text("um\ndois\n")
    git(committed_repo, "commit", "-q", "-am", "x")
    assert len(tools_for(committed_service).blame("a.txt", first)) == 1


@pytest.mark.parametrize("path", ["", "-x", "a\0b"])
def test_blame_rejects_bad_paths(committed_service: GitService, path: str) -> None:
    with pytest.raises(GitCommandError):
        tools_for(committed_service).blame(path)


def test_blame_rejects_bad_hash(committed_service: GitService) -> None:
    with pytest.raises(GitCommandError):
        tools_for(committed_service).blame("a.txt", "--output=x")


def test_resolve_ref_rejects_options_and_unknown(committed_service: GitService) -> None:
    tools = tools_for(committed_service)
    for bad in ("", "--output=/tmp/x", "nao-existe", "a b"):
        with pytest.raises(HistoryToolError):
            tools.resolve_ref(bad)
    assert len(tools.resolve_ref("main")) == 40


def test_compare_lists_files_and_distance(
    committed_repo: Path, committed_service: GitService
) -> None:
    git(committed_repo, "switch", "-q", "-c", "feat")
    commit_file(committed_repo, "n.txt", "novo\n")
    (committed_repo / "a.txt").write_text("um\nmais\n")
    git(committed_repo, "commit", "-q", "-am", "muda a")
    git(committed_repo, "switch", "-q", "main")
    commit_file(committed_repo, "m.txt")
    tools = tools_for(committed_service)
    result = tools.compare("main", "feat")
    assert (result.only_left, result.only_right) == (1, 2)
    by_path = {f.path: f for f in result.files}
    assert by_path["n.txt"].status == "A" and by_path["m.txt"].status == "D"
    assert by_path["a.txt"].status == "M" and by_path["a.txt"].additions == 1
    diff = tools.compare_diff(result.left, result.right, by_path["a.txt"])
    assert "+mais" in diff.text and "n.txt" not in diff.text
    assert "n.txt" in tools.compare_diff(result.left, result.right, None).text


def test_compare_same_ref_is_empty(committed_service: GitService) -> None:
    result = tools_for(committed_service).compare("main", "main")
    assert result.files == () and (result.only_left, result.only_right) == (0, 0)


def test_list_refs_groups_kinds(
    tracked: tuple[Path, Path], service_for: Callable[[Path], GitService]
) -> None:
    repo, _remote = tracked
    git(repo, "tag", "v1")
    git(repo, "branch", "outra")
    kinds = [(c.kind, c.name) for c in tools_for(service_for(repo)).list_refs()]
    assert kinds == [
        ("branch", "main"),
        ("branch", "outra"),
        ("remote", "origin/main"),
        ("tag", "v1"),
    ]


def test_file_at_and_restore(committed_repo: Path, committed_service: GitService) -> None:
    first = head(committed_repo)
    (committed_repo / "a.txt").write_text("mudou\n")
    git(committed_repo, "commit", "-q", "-am", "muda")
    tools = tools_for(committed_service)
    assert tools.file_at(first, "a.txt").text == "um\n"
    tools.restore_file(first, "a.txt")
    assert (committed_repo / "a.txt").read_text() == "um\n"
    assert git(committed_repo, "diff", "--cached", "--name-only").strip() == ""
    assert git(committed_repo, "diff", "--name-only").strip() == "a.txt"


def test_file_at_binary_and_missing(committed_repo: Path, committed_service: GitService) -> None:
    (committed_repo / "b.bin").write_bytes(b"\0\1\2")
    git(committed_repo, "add", "b.bin")
    git(committed_repo, "commit", "-q", "-m", "bin")
    tools = tools_for(committed_service)
    assert tools.file_at(head(committed_repo), "b.bin").binary
    with pytest.raises(GitCommandError):
        tools.file_at(head(committed_repo), "nao-existe.txt")
    with pytest.raises(GitCommandError):
        tools.restore_file(git(committed_repo, "rev-parse", "HEAD~0").strip(), "nao-existe.txt")


def test_file_at_rejects_bad_input(committed_service: GitService) -> None:
    tools = tools_for(committed_service)
    with pytest.raises(GitCommandError):
        tools.file_at("main", "a.txt")
    with pytest.raises(GitCommandError):
        tools.file_at("a" * 40, "-p")


def test_parse_reflog_skips_garbage() -> None:
    sep = "\x1f"
    good = sep.join(["a" * 40, "HEAD@{0}", "commit: x", "2 minutes ago", "x"])
    entries = parse_reflog(f"{good}\0lixo\0")
    assert len(entries) == 1 and entries[0].selector == "HEAD@{0}"


def test_reflog_lists_head_movements(committed_repo: Path, committed_service: GitService) -> None:
    commit_file(committed_repo, "b.txt")
    git(committed_repo, "switch", "-q", "-c", "outra")
    entries = tools_for(committed_service).reflog()
    actions = [e.action for e in entries]
    assert actions[0].startswith("checkout: moving from main to outra")
    assert "commit: add b.txt" in actions and "commit (initial): inicial" in actions


def test_reflog_empty_without_commits(service: GitService) -> None:
    assert tools_for(service).reflog() == []


def test_reset_to_recovers_undone_commit(
    committed_repo: Path, committed_service: GitService
) -> None:
    commit_file(committed_repo, "b.txt", "dois\n")
    lost = head(committed_repo)
    git(committed_repo, "reset", "-q", "--hard", "HEAD~1")
    assert not (committed_repo / "b.txt").exists()
    tools = tools_for(committed_service)
    assert any(e.full_hash == lost for e in tools.reflog())
    tools.reset_to(lost)
    assert head(committed_repo) == lost and (committed_repo / "b.txt").exists()


def test_reset_to_keeps_uncommitted_changes_or_refuses(
    committed_repo: Path, committed_service: GitService
) -> None:
    first = head(committed_repo)
    (committed_repo / "a.txt").write_text("mudou\n")
    git(committed_repo, "commit", "-q", "-am", "muda a")
    (committed_repo / "a.txt").write_text("sujo\n")
    tools = tools_for(committed_service)
    with pytest.raises(GitCommandError):
        tools.reset_to(first)
    assert (committed_repo / "a.txt").read_text() == "sujo\n"


def test_reset_to_rejects_non_hash(committed_service: GitService) -> None:
    with pytest.raises(GitCommandError):
        tools_for(committed_service).reset_to("HEAD~1")


def test_local_commits_and_only_local_log(
    tracked: tuple[Path, Path], service_for: Callable[[Path], GitService]
) -> None:
    repo, _remote = tracked
    service = service_for(repo)
    assert service.local_commits().hashes == frozenset()
    commit_file(repo, "b.txt")
    commit_file(repo, "c.txt")
    local = service.local_commits()
    assert local.has_remote and len(local.hashes) == 2 and head(repo) in local.hashes
    assert [c.subject for c in service.log(only_local=True)] == ["add c.txt", "add b.txt"]
    git(repo, "switch", "-q", "-c", "outra")
    commit_file(repo, "d.txt")
    git(repo, "switch", "-q", "main")
    assert len(service.local_commits().hashes) == 2
    assert len(service.local_commits(all_branches=True).hashes) == 3
    assert len(service.log(only_local=True, all_branches=True)) == 3
    git(repo, "push", "-q")
    assert service.local_commits().hashes == frozenset()


def test_local_commits_without_remote(committed_service: GitService) -> None:
    local = committed_service.local_commits()
    assert not local.has_remote and local.hashes == frozenset()


def test_undo_through_local_commits(
    tracked: tuple[Path, Path], service_for: Callable[[Path], GitService]
) -> None:
    repo, _remote = tracked
    published = head(repo)
    commit_file(repo, "b.txt")
    oldest = head(repo)
    commit_file(repo, "c.txt")
    commit_file(repo, "d.txt")
    tools = tools_for(service_for(repo))
    with pytest.raises(HistoryToolError, match="--force"):
        tools.undo_range(published)
    plan = tools.undo_range(oldest)
    assert [c.subject for c in plan.commits] == ["add d.txt", "add c.txt", "add b.txt"]
    with pytest.raises(HistoryToolError):
        tools.undo_through(oldest, "0" * 40)
    tools.undo_through(oldest, plan.head)
    assert head(repo) == published
    staged = git(repo, "diff", "--cached", "--name-only").split()
    assert staged == ["b.txt", "c.txt", "d.txt"]


def test_undo_range_rejects_other_branch_and_merges(
    committed_repo: Path, committed_service: GitService
) -> None:
    git(committed_repo, "switch", "-q", "-c", "topo")
    commit_file(committed_repo, "t.txt")
    other = head(committed_repo)
    git(committed_repo, "switch", "-q", "main")
    commit_file(committed_repo, "m.txt")
    tools = tools_for(committed_service)
    with pytest.raises(HistoryToolError, match="não faz parte"):
        tools.undo_range(other)
    mine = head(committed_repo)
    git(committed_repo, "merge", "-q", "--no-ff", "--no-edit", "topo")
    with pytest.raises(HistoryToolError, match="merge"):
        tools.undo_range(mine)
    with pytest.raises(GitCommandError):
        tools.undo_range("HEAD")
