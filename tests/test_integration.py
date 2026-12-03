"""Cherry-pick, merge with preview and in-progress operations (real repositories)."""

from __future__ import annotations

from pathlib import Path

import pytest

from gitprism.git.integration import (
    IntegrationError,
    IntegrationService,
    Operation,
    OutcomeKind,
    parse_merge_tree,
)
from gitprism.git.runner import GitRunner
from tests.conftest import git


def _service(repo: Path) -> IntegrationService:
    return IntegrationService(GitRunner("git", repo))


def _commit(repo: Path, name: str, text: str, message: str) -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    git(repo, "add", "--", name)
    git(repo, "commit", "-qm", message)


@pytest.fixture
def branches(committed_repo: Path) -> Path:
    """main with a.txt; dev with three commits (b, c, d) that also change a.txt."""
    git(committed_repo, "switch", "-q", "-c", "dev")
    _commit(committed_repo, "b.txt", "b\n", "add b")
    _commit(committed_repo, "c [1].txt", "c\n", "add c")
    _commit(committed_repo, "a.txt", "dev\n", "dev muda a")
    git(committed_repo, "switch", "-q", "main")
    return committed_repo


def test_pick_candidates_and_cherry_pick_range(branches: Path) -> None:
    svc = _service(branches)
    commits = svc.pick_candidates("dev", "main")
    assert [c.subject for c in commits] == ["dev muda a", "add c", "add b"]
    git(branches, "switch", "-q", "dev")
    oldest_first = list(reversed(commits[1:]))
    outcome = svc.cherry_pick("main", oldest_first)
    assert outcome.kind is OutcomeKind.DONE
    assert git(branches, "branch", "--show-current").strip() == "main"
    log = git(branches, "log", "--format=%s", "-3").split("\n")
    assert log[:2] == ["add c", "add b"]
    assert (branches / "c [1].txt").exists()


def test_cherry_pick_conflict_continue_and_abort(branches: Path) -> None:
    _commit(branches, "a.txt", "main\n", "main muda a")
    svc = _service(branches)
    pick = [c for c in svc.pick_candidates("dev", "main") if c.subject == "dev muda a"]
    outcome = svc.cherry_pick("main", pick)
    assert outcome.kind is OutcomeKind.CONFLICTS
    assert svc.in_progress() is Operation.CHERRY_PICK
    with pytest.raises(IntegrationError, match="conflito"):
        svc.continue_operation()
    with pytest.raises(IntegrationError, match="em andamento"):
        svc.cherry_pick("main", pick)
    svc.abort_operation()
    assert svc.in_progress() is None
    assert (branches / "a.txt").read_text() == "main\n"
    svc.cherry_pick("main", pick)
    (branches / "a.txt").write_text("resolvido\n")
    git(branches, "add", "a.txt")
    assert svc.continue_operation().kind is OutcomeKind.DONE
    assert git(branches, "log", "-1", "--format=%s").strip() == "dev muda a"


def test_cherry_pick_requires_clean_tree_and_rejects_merge_commit(branches: Path) -> None:
    svc = _service(branches)
    commits = svc.pick_candidates("dev", "main")
    (branches / "a.txt").write_text("sujo\n")
    with pytest.raises(IntegrationError, match="não commitadas"):
        svc.cherry_pick("main", commits[:1])
    git(branches, "checkout", "--", "a.txt")
    git(branches, "merge", "-q", "--no-ff", "--no-edit", "dev")
    git(branches, "switch", "-q", "-c", "other", "HEAD~1")
    merge = [c for c in svc.pick_candidates("main", "other") if c.parents > 1]
    with pytest.raises(IntegrationError, match="merge"):
        svc.cherry_pick("other", merge)
    with pytest.raises(IntegrationError):
        svc.cherry_pick("other", [])


def test_merge_preview_clean_and_conflict(branches: Path) -> None:
    svc = _service(branches)
    head = git(branches, "rev-parse", "HEAD")
    preview = svc.merge_preview("dev")
    assert not preview.already_merged and not preview.has_conflicts
    assert {f.path for f in preview.files} == {"a.txt", "b.txt", "c [1].txt"}
    assert preview.tree is not None
    assert "+dev" in svc.merge_file_diff(preview.tree, "a.txt").text
    _commit(branches, "a.txt", "main\n", "main muda a")
    preview = svc.merge_preview("dev")
    assert preview.conflicts == frozenset({"a.txt"})
    assert git(branches, "status", "--porcelain").strip() == ""
    assert git(branches, "rev-parse", "HEAD") != head  # only the test commit moved HEAD
    with pytest.raises(IntegrationError, match="diferente"):
        svc.merge_preview("main")


def test_merge_all_and_already_merged(branches: Path) -> None:
    svc = _service(branches)
    assert svc.merge_all("dev").kind is OutcomeKind.DONE
    assert git(branches, "rev-list", "--parents", "-1", "HEAD").count(" ") == 2
    assert svc.merge_preview("dev").already_merged


def test_merge_all_conflict_then_abort(branches: Path) -> None:
    _commit(branches, "a.txt", "main\n", "main muda a")
    svc = _service(branches)
    assert svc.merge_all("dev").kind is OutcomeKind.CONFLICTS
    assert svc.in_progress() is Operation.MERGE
    svc.abort_operation()
    assert svc.in_progress() is None and (branches / "a.txt").read_text() == "main\n"


def test_merge_partial_only_selected_files(branches: Path) -> None:
    _commit(branches, "a.txt", "main\n", "main muda a")
    (branches / "solto.txt").write_text("não rastreado\n")
    svc = _service(branches)
    with pytest.raises(IntegrationError, match="conflito"):
        svc.merge_partial("dev", ["a.txt"], "parcial")
    outcome = svc.merge_partial("dev", ["c [1].txt"], "Traz c de dev")
    assert outcome.kind is OutcomeKind.DONE
    assert git(branches, "show", "--name-only", "--format=%s", "HEAD").split("\n")[:3] == [
        "Traz c de dev",
        "",
        "c [1].txt",
    ]
    assert not (branches / "b.txt").exists()
    assert (branches / "a.txt").read_text() == "main\n"
    assert git(branches, "rev-list", "--parents", "-1", "HEAD").count(" ") == 1
    assert (branches / "solto.txt").exists()
    with pytest.raises(IntegrationError, match="fora da prévia"):
        svc.merge_partial("dev", ["inexistente.txt"], "x")


def test_merge_partial_deleted_file(branches: Path) -> None:
    git(branches, "switch", "-q", "dev")
    git(branches, "rm", "-q", "a.txt")
    git(branches, "commit", "-qm", "remove a")
    git(branches, "switch", "-q", "main")
    svc = _service(branches)
    svc.merge_partial("dev", ["a.txt"], "remove a de main")
    assert not (branches / "a.txt").exists()


def test_branch_names_validated(branches: Path) -> None:
    svc = _service(branches)
    with pytest.raises(Exception, match="'-'"):
        svc.pick_candidates("--output=x", "main")
    with pytest.raises(Exception, match="espaços"):
        svc.merge_preview("a b")


def test_parse_merge_tree() -> None:
    tree = "a" * 40
    assert parse_merge_tree(f"{tree}\0x\0y z\0") == (tree, frozenset({"x", "y z"}))
    with pytest.raises(Exception, match="inesperada"):
        parse_merge_tree("lixo\0")
