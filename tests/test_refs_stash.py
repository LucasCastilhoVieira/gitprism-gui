"""Branches/tags/fetch, stash, revert and the extended log (real repositories)."""

from __future__ import annotations

from pathlib import Path

import pytest

from gitprism.git.errors import BranchExistsError, InvalidBranchNameError
from gitprism.git.integration import IntegrationService, Operation, OutcomeKind
from gitprism.git.models import LogFilter, LogFilterKind
from gitprism.git.refs import RefError, RefService
from gitprism.git.runner import GitRunner
from gitprism.git.service import GitService, parse_refs
from gitprism.git.stash import StashError, StashService
from tests.conftest import clone, commit_file, git, make_remote


def _runner(repo: Path) -> GitRunner:
    return GitRunner("git", repo)


def test_log_has_email_parents_refs_and_all_branches(committed_repo: Path) -> None:
    git(committed_repo, "config", "user.email", "ana@exemplo.com")
    git(committed_repo, "switch", "-q", "-c", "dev")
    commit_file(committed_repo, "d.txt")
    git(committed_repo, "tag", "v1")
    git(committed_repo, "switch", "-q", "main")
    service = GitService(_runner(committed_repo))
    head_only = service.log()
    assert len(head_only) == 1 and head_only[0].parents == ()
    assert "HEAD" in head_only[0].refs and "refs/heads/main" in head_only[0].refs
    every = service.log(all_branches=True)
    assert len(every) == 2
    tip = every[0]
    assert tip.author_email == "ana@exemplo.com"
    assert tip.parents == (every[1].full_hash,)
    assert "refs/heads/dev" in tip.refs and "refs/tags/v1" in tip.refs
    by_email = service.log(
        log_filter=LogFilter(LogFilterKind.AUTHOR, "ANA@exemplo"), all_branches=True
    )
    assert [c.full_hash for c in by_email] == [tip.full_hash]
    found = service.log(log_filter=LogFilter(LogFilterKind.HASH, tip.full_hash[:8]))
    assert found == []  # dev is not reachable from HEAD
    found = service.log(
        log_filter=LogFilter(LogFilterKind.HASH, tip.full_hash[:8]), all_branches=True
    )
    assert [c.full_hash for c in found] == [tip.full_hash]


def test_parse_refs() -> None:
    assert parse_refs("HEAD -> refs/heads/main, refs/remotes/origin/main, tag: refs/tags/v1") == (
        "HEAD",
        "refs/heads/main",
        "refs/remotes/origin/main",
        "refs/tags/v1",
    )
    assert parse_refs("refs/stash") == ()
    assert parse_refs("") == ()


def test_delete_rename_and_branch_at(committed_repo: Path) -> None:
    refs = RefService(_runner(committed_repo))
    head = git(committed_repo, "rev-parse", "HEAD").strip()
    refs.create_branch_at("feature/x", head, switch=False)
    assert git(committed_repo, "branch", "--show-current").strip() == "main"
    with pytest.raises(BranchExistsError):
        refs.create_branch_at("feature/x", head, switch=False)
    refs.rename_branch("feature/x", "feature/y")
    assert "feature/y" in git(committed_repo, "branch", "--list")
    with pytest.raises(RefError, match="atual"):
        refs.delete_branch("main")
    git(committed_repo, "switch", "-q", "feature/y")
    commit_file(committed_repo, "only-here.txt")
    git(committed_repo, "switch", "-q", "main")
    with pytest.raises(RefError, match="não força"):
        refs.delete_branch("feature/y")
    assert "feature/y" in git(committed_repo, "branch", "--list")
    refs.create_branch_at("solta", head, switch=True)
    assert git(committed_repo, "branch", "--show-current").strip() == "solta"
    git(committed_repo, "switch", "-q", "main")
    refs.delete_branch("solta")
    assert "solta" not in git(committed_repo, "branch", "--list")
    with pytest.raises((InvalidBranchNameError, RefError)):
        refs.rename_branch("main", "--force")


def test_tags(committed_repo: Path) -> None:
    refs = RefService(_runner(committed_repo))
    head = git(committed_repo, "rev-parse", "HEAD").strip()
    refs.create_tag("v1.0", head)
    refs.create_tag("v1.1", head, "Versão 1.1")
    assert git(committed_repo, "cat-file", "-t", "v1.1").strip() == "tag"
    assert git(committed_repo, "cat-file", "-t", "v1.0").strip() == "commit"
    with pytest.raises(RefError, match="já existe"):
        refs.create_tag("v1.0", head)
    for bad in ("-x", "a b", "a..b", ""):
        with pytest.raises(RefError):
            refs.create_tag(bad, head)


def test_fetch_and_checkout_remote(tmp_path: Path, committed_repo: Path) -> None:
    refs = RefService(_runner(committed_repo))
    with pytest.raises(RefError, match="remote"):
        refs.fetch()
    remote = make_remote(tmp_path, committed_repo)
    other = clone(tmp_path, remote, "other")
    git(other, "switch", "-q", "-c", "feature/remota")
    commit_file(other, "r.txt")
    git(other, "push", "-q", "origin", "feature/remota")
    refs.fetch()
    names = [b.name for b in refs.remote_branches()]
    assert "origin/feature/remota" in names and "origin/HEAD" not in names
    branch = next(b for b in refs.remote_branches() if b.name == "origin/feature/remota")
    assert branch.short_name == "feature/remota"
    refs.checkout_remote(branch.name, branch.short_name)
    assert git(committed_repo, "branch", "--show-current").strip() == "feature/remota"
    upstream = git(committed_repo, "rev-parse", "--abbrev-ref", "@{upstream}").strip()
    assert upstream == "origin/feature/remota"
    with pytest.raises(RefError, match="não encontrada"):
        refs.checkout_remote("origin/nada", "nada")


def test_stash_cycle(committed_repo: Path) -> None:
    stash = StashService(_runner(committed_repo))
    with pytest.raises(StashError, match="Não há"):
        stash.save()
    (committed_repo / "a.txt").write_text("mudou\n")
    (committed_repo / "novo [1].txt").write_text("n\n")
    with pytest.raises(StashError):
        stash.show("stash@{0}; rm -rf /")
    stash.save("primeiro", include_untracked=True)
    assert not (committed_repo / "novo [1].txt").exists()
    assert (committed_repo / "a.txt").read_text() != "mudou\n"
    entries = stash.list()
    assert [e.ref for e in entries] == ["stash@{0}"] and "primeiro" in entries[0].message
    assert "+mudou" in stash.show("stash@{0}").text
    assert stash.apply("stash@{0}", remove=False)
    assert (committed_repo / "a.txt").read_text() == "mudou\n"
    assert len(stash.list()) == 1
    git(committed_repo, "checkout", "--", "a.txt")
    (committed_repo / "novo [1].txt").unlink()
    assert stash.apply("stash@{0}", remove=True)
    assert stash.list() == []
    (committed_repo / "a.txt").write_text("outra\n")
    stash.save()
    stash.drop("stash@{0}")
    assert stash.list() == []


def test_stash_pop_conflict_keeps_entry(committed_repo: Path) -> None:
    stash = StashService(_runner(committed_repo))
    (committed_repo / "a.txt").write_text("guardado\n")
    stash.save()
    (committed_repo / "a.txt").write_text("commitado\n")
    git(committed_repo, "commit", "-qam", "muda a")
    assert stash.apply("stash@{0}", remove=True) is False
    assert len(stash.list()) == 1


def test_revert_plain_merge_and_conflict(committed_repo: Path) -> None:
    integration = IntegrationService(_runner(committed_repo))
    commit_file(committed_repo, "b.txt", "b\n")
    target = git(committed_repo, "rev-parse", "HEAD").strip()
    assert integration.revert(target, merge=False).kind is OutcomeKind.DONE
    assert not (committed_repo / "b.txt").exists()
    git(committed_repo, "switch", "-q", "-c", "dev")
    commit_file(committed_repo, "c.txt", "c\n")
    git(committed_repo, "switch", "-q", "main")
    git(committed_repo, "merge", "-q", "--no-ff", "--no-edit", "dev")
    merge_hash = git(committed_repo, "rev-parse", "HEAD").strip()
    assert integration.revert(merge_hash, merge=True).kind is OutcomeKind.DONE
    assert not (committed_repo / "c.txt").exists()
    commit_file(committed_repo, "a.txt", "primeira versão\n")
    first = git(committed_repo, "rev-parse", "HEAD").strip()
    commit_file(committed_repo, "a.txt", "dois\n")
    outcome = integration.revert(first, merge=False)
    assert outcome.kind is OutcomeKind.CONFLICTS
    assert integration.in_progress() is Operation.REVERT
    integration.abort_operation()
    assert integration.in_progress() is None
    assert (committed_repo / "a.txt").read_text() == "dois\n"
