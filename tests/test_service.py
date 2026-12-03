from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import pytest

from gitprism.git.errors import (
    BareRepositoryError,
    BranchExistsError,
    DetachedHeadError,
    GitCommandError,
    InvalidBranchNameError,
    NoRemoteError,
    NotARepositoryError,
    NoUpstreamError,
)
from gitprism.git.models import FileChange, Group
from gitprism.git.runner import GitRunner
from gitprism.git.service import (
    MAX_DIFF_LINES,
    GitService,
    build_diff_result,
    open_repository,
    parse_log,
    parse_status,
)
from tests.conftest import GIT, git, init_repo


def change(service: GitService, group: Group, path: str) -> FileChange:
    return next(c for c in service.status().changes if c.group is group and c.path == path)


def test_not_a_repo(tmp_path: Path) -> None:
    with pytest.raises(NotARepositoryError):
        open_repository(GitRunner(GIT, tmp_path))


def test_bare_repo(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q", "--bare", "b.git")
    with pytest.raises(BareRepositoryError):
        open_repository(GitRunner(GIT, tmp_path / "b.git"))


def test_subdirectory_resolves_root(repo: Path, service_for: Callable[[Path], GitService]) -> None:
    sub = repo / "x" / "y"
    sub.mkdir(parents=True)
    assert service_for(sub).root == repo.resolve()


def test_status_groups(committed_repo: Path, committed_service: GitService) -> None:
    (committed_repo / "a.txt").write_text("dois\n")
    (committed_repo / "novo.txt").write_text("x")
    (committed_repo / "staged.txt").write_text("s")
    git(committed_repo, "add", "staged.txt")
    snap = committed_service.status()
    assert [c.path for c in snap.staged] == ["staged.txt"]
    assert [c.path for c in snap.unstaged] == ["a.txt"]
    assert [c.path for c in snap.untracked] == ["novo.txt"]
    assert snap.branch == "main"
    assert snap.has_commits


def test_status_clean(committed_service: GitService) -> None:
    assert committed_service.status().changes == ()


def test_file_in_two_groups(committed_repo: Path, committed_service: GitService) -> None:
    (committed_repo / "a.txt").write_text("dois\n")
    git(committed_repo, "add", "a.txt")
    (committed_repo / "a.txt").write_text("tres\n")
    snap = committed_service.status()
    assert [c.path for c in snap.staged] == ["a.txt"]
    assert [c.path for c in snap.unstaged] == ["a.txt"]


def test_status_rename(committed_repo: Path, committed_service: GitService) -> None:
    git(committed_repo, "mv", "a.txt", "b.txt")
    staged = committed_service.status().staged
    assert staged[0].path == "b.txt"
    assert staged[0].orig_path == "a.txt"
    assert staged[0].label == "a.txt → b.txt"


def test_status_unborn(service: GitService, repo: Path) -> None:
    (repo / "f").write_text("x")
    snap = service.status()
    assert not snap.has_commits
    assert snap.branch == "main"


def test_status_detached(committed_repo: Path, committed_service: GitService) -> None:
    git(committed_repo, "checkout", "-q", "--detach")
    snap = committed_service.status()
    assert snap.detached
    assert snap.head_short


def test_parse_status_tracking_and_conflict() -> None:
    out = "## main...origin/main [ahead 2, behind 3]\0UU conf.txt\0"
    snap = parse_status(out)
    assert (snap.ahead, snap.behind, snap.upstream) == (2, 3, "origin/main")
    assert snap.conflicts[0].path == "conf.txt"
    assert parse_status("## main...origin/main [gone]\0").ahead == 0
    assert parse_status("## Initial commit on dev\0").branch == "dev"


def test_dangerous_filenames_parsed(committed_repo: Path, committed_service: GitService) -> None:
    names = ["com espaço.txt", 'aspas".txt', "-rf; touch pwned", "acentuação.txt", "$(id).txt"]
    for name in names:
        (committed_repo / name).write_text("x")
    paths = {c.path for c in committed_service.status().untracked}
    assert paths == set(names)


def test_stage_and_unstage(committed_repo: Path, committed_service: GitService) -> None:
    (committed_repo / "a.txt").write_text("dois\n")
    committed_service.stage(change(committed_service, Group.UNSTAGED, "a.txt"))
    assert git(committed_repo, "diff", "--cached", "--name-only").strip() == "a.txt"
    committed_service.unstage(change(committed_service, Group.STAGED, "a.txt"), has_commits=True)
    assert git(committed_repo, "diff", "--cached", "--name-only").strip() == ""
    assert (committed_repo / "a.txt").read_text() == "dois\n"


def test_stage_dangerous_name_only_that_file(
    committed_repo: Path, committed_service: GitService
) -> None:
    (committed_repo / "-rf; touch pwned").write_text("x")
    (committed_repo / "outro.txt").write_text("y")
    committed_service.stage(change(committed_service, Group.UNTRACKED, "-rf; touch pwned"))
    assert git(committed_repo, "diff", "--cached", "--name-only").strip() == "-rf; touch pwned"
    assert not (committed_repo / "pwned").exists()


def test_stage_deleted_file(committed_repo: Path, committed_service: GitService) -> None:
    (committed_repo / "a.txt").unlink()
    committed_service.stage(change(committed_service, Group.UNSTAGED, "a.txt"))
    assert committed_service.status().staged[0].code == "D"


def test_stage_all_unstage_all(committed_repo: Path, committed_service: GitService) -> None:
    (committed_repo / "a.txt").write_text("dois\n")
    (committed_repo / "n.txt").write_text("n")
    committed_service.stage_all()
    assert len(committed_service.status().staged) == 2
    committed_service.unstage_all(has_commits=True)
    snap = committed_service.status()
    assert not snap.staged
    assert (committed_repo / "n.txt").read_text() == "n"


def test_unstage_without_commits(service: GitService, repo: Path) -> None:
    (repo / "f.txt").write_text("x")
    service.stage_all()
    service.unstage(change(service, Group.STAGED, "f.txt"), has_commits=False)
    assert [c.path for c in service.status().untracked] == ["f.txt"]
    service.stage_all()
    service.unstage_all(has_commits=False)
    assert not service.status().staged


def test_commit(committed_repo: Path, committed_service: GitService) -> None:
    (committed_repo / "b.txt").write_text("b")
    committed_service.stage_all()
    short = committed_service.commit("feat: x")
    assert git(committed_repo, "log", "-1", "--format=%s").strip() == "feat: x"
    assert git(committed_repo, "rev-parse", "--short", "HEAD").strip() == short


def test_commit_message_shell_chars(committed_repo: Path, committed_service: GitService) -> None:
    (committed_repo / "b.txt").write_text("b")
    committed_service.stage_all()
    message = 'a "b" $(whoami); `id`'
    committed_service.commit(message)
    assert git(committed_repo, "log", "-1", "--format=%s").strip() == message


def test_commit_empty_message(committed_service: GitService) -> None:
    with pytest.raises(GitCommandError, match="obrigatória"):
        committed_service.commit("   \n ")


def test_commit_hook_failure(committed_repo: Path, committed_service: GitService) -> None:
    hook = committed_repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho 'hook rejeitou' >&2\nexit 1\n")
    hook.chmod(0o755)
    (committed_repo / "b.txt").write_text("b")
    committed_service.stage_all()
    with pytest.raises(GitCommandError, match="hook rejeitou"):
        committed_service.commit("teste")
    assert git(committed_repo, "rev-list", "--count", "HEAD").strip() == "1"


def test_commit_without_identity(
    committed_repo: Path, committed_service: GitService, monkeypatch: pytest.MonkeyPatch
) -> None:
    git(committed_repo, "config", "--unset", "user.name")
    git(committed_repo, "config", "--unset", "user.email")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "")
    monkeypatch.setenv("EMAIL", "")
    (committed_repo / "b.txt").write_text("b")
    committed_service.stage_all()
    with pytest.raises(GitCommandError):
        committed_service.commit("x")


def test_branches_and_switch(committed_repo: Path, committed_service: GitService) -> None:
    git(committed_repo, "branch", "dev")
    branches = committed_service.branches()
    assert [(b.name, b.current) for b in branches] == [("dev", False), ("main", True)]
    committed_service.switch_branch("dev")
    assert git(committed_repo, "branch", "--show-current").strip() == "dev"


def test_create_branch(committed_repo: Path, committed_service: GitService) -> None:
    before = git(committed_repo, "rev-parse", "HEAD")
    committed_service.create_branch("feature/x")
    assert git(committed_repo, "branch", "--show-current").strip() == "feature/x"
    assert git(committed_repo, "rev-parse", "HEAD") == before


@pytest.mark.parametrize("name", ["", "a b", "-x", "a..b", "a~b", "a^b", "a:b", "x.lock", "a\tb"])
def test_invalid_branch_names(
    committed_repo: Path, committed_service: GitService, name: str
) -> None:
    with pytest.raises(InvalidBranchNameError):
        committed_service.create_branch(name)
    assert [b.name for b in committed_service.branches()] == ["main"]


def test_duplicate_branch(committed_repo: Path, committed_service: GitService) -> None:
    git(committed_repo, "branch", "dev")
    with pytest.raises(BranchExistsError, match="já existe"):
        committed_service.create_branch("dev")
    assert git(committed_repo, "branch", "--show-current").strip() == "main"


def test_switch_blocked_by_local_changes(
    committed_repo: Path, committed_service: GitService
) -> None:
    git(committed_repo, "switch", "-q", "-c", "dev")
    (committed_repo / "a.txt").write_text("dev\n")
    git(committed_repo, "commit", "-q", "-am", "dev")
    git(committed_repo, "switch", "-q", "main")
    (committed_repo / "a.txt").write_text("local\n")
    with pytest.raises(GitCommandError):
        committed_service.switch_branch("dev")
    assert git(committed_repo, "branch", "--show-current").strip() == "main"
    assert (committed_repo / "a.txt").read_text() == "local\n"


def test_switch_rejects_option_like_name(committed_service: GitService) -> None:
    with pytest.raises(InvalidBranchNameError):
        committed_service.switch_branch("--detach")


def test_log_pagination(repo: Path, service: GitService) -> None:
    git(repo, "commit", "-q", "--allow-empty", "-m", "c0")
    for i in range(1, 250):
        git(repo, "commit", "-q", "--allow-empty", "-m", f"c{i}")
    first = service.log()
    assert len(first) == 200
    assert first[0].subject == "c249"
    rest = service.log(skip=200)
    assert len(rest) == 50
    assert rest[-1].subject == "c0"
    assert first[0].short_hash == first[0].full_hash[:7]


def test_log_without_commits(service: GitService) -> None:
    assert service.log() == []


def test_parse_log_ignores_garbage() -> None:
    assert parse_log("lixo\0") == []


def test_diff_unstaged_and_staged(committed_repo: Path, committed_service: GitService) -> None:
    (committed_repo / "a.txt").write_text("dois [bold]x[/bold]\n")
    result = committed_service.diff(change(committed_service, Group.UNSTAGED, "a.txt"))
    assert "+dois [bold]x[/bold]" in result.text
    git(committed_repo, "add", "a.txt")
    staged = committed_service.diff(change(committed_service, Group.STAGED, "a.txt"))
    assert "+dois" in staged.text


def test_diff_untracked_text_and_binary(
    committed_repo: Path, committed_service: GitService
) -> None:
    (committed_repo / "t.txt").write_text("linha\n")
    (committed_repo / "b.bin").write_bytes(b"\x00\x01\x02binary\x00")
    text = committed_service.diff(change(committed_service, Group.UNTRACKED, "t.txt"))
    assert "+linha" in text.text
    binary = committed_service.diff(change(committed_service, Group.UNTRACKED, "b.bin"))
    assert binary.binary


def test_diff_non_utf8(committed_repo: Path, committed_service: GitService) -> None:
    (committed_repo / "l.txt").write_bytes(b"caf\xe9\n")
    result = committed_service.diff(change(committed_service, Group.UNTRACKED, "l.txt"))
    assert "caf" in result.text


def test_build_diff_truncates() -> None:
    text = "\n".join(f"+l{i}" for i in range(MAX_DIFF_LINES + 7))
    result = build_diff_result(text)
    assert result.omitted_lines == 7
    assert len(result.text.splitlines()) == MAX_DIFF_LINES


def make_remote(tmp_path: Path, repo: Path) -> Path:
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    git(repo, "remote", "add", "origin", str(remote))
    return remote


def test_push_without_remote(committed_service: GitService) -> None:
    with pytest.raises(NoRemoteError, match="Nenhum remote"):
        committed_service.push()
    with pytest.raises(NoRemoteError):
        committed_service.pull()


def test_push_requires_confirmation_for_upstream(
    tmp_path: Path, committed_repo: Path, committed_service: GitService
) -> None:
    remote = make_remote(tmp_path, committed_repo)
    assert committed_service.needs_upstream()
    with pytest.raises(NoUpstreamError):
        committed_service.push()
    with pytest.raises(NoUpstreamError, match="sem upstream"):
        committed_service.pull()
    committed_service.push(set_upstream=True)
    assert (
        git(remote, "rev-parse", "main").strip() == git(committed_repo, "rev-parse", "HEAD").strip()
    )
    assert not committed_service.needs_upstream()
    assert committed_service.status().upstream == "origin/main"


def test_push_and_pull_ff(
    tmp_path: Path, committed_repo: Path, committed_service: GitService
) -> None:
    remote = make_remote(tmp_path, committed_repo)
    committed_service.push(set_upstream=True)
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(remote), str(other))
    git(other, "config", "user.name", "O")
    git(other, "config", "user.email", "o@example.com")
    git(other, "commit", "-q", "--allow-empty", "-m", "r1")
    git(other, "push", "-q")
    git(committed_repo, "fetch", "-q")
    assert committed_service.status().behind == 1
    committed_service.pull()
    assert committed_service.status().behind == 0
    git(committed_repo, "commit", "-q", "--allow-empty", "-m", "l1")
    assert committed_service.status().ahead == 1
    committed_service.push()
    assert committed_service.status().ahead == 0


def test_push_rejected_and_pull_diverged(
    tmp_path: Path, committed_repo: Path, committed_service: GitService
) -> None:
    remote = make_remote(tmp_path, committed_repo)
    committed_service.push(set_upstream=True)
    other = init_repo(tmp_path / "other")
    git(other, "remote", "add", "origin", str(remote))
    git(other, "pull", "-q", "origin", "main")
    git(other, "commit", "-q", "--allow-empty", "-m", "remoto")
    git(other, "push", "-q", "origin", "main")
    git(committed_repo, "commit", "-q", "--allow-empty", "-m", "local")
    head = git(committed_repo, "rev-parse", "HEAD")
    remote_head = git(remote, "rev-parse", "main")
    with pytest.raises(GitCommandError):
        committed_service.push()
    assert git(remote, "rev-parse", "main") == remote_head
    git(committed_repo, "fetch", "-q")
    with pytest.raises(GitCommandError):
        committed_service.pull()
    assert git(committed_repo, "rev-parse", "HEAD") == head


def test_push_pull_detached(committed_repo: Path, committed_service: GitService) -> None:
    git(committed_repo, "checkout", "-q", "--detach")
    with pytest.raises(DetachedHeadError):
        committed_service.push()
    with pytest.raises(DetachedHeadError):
        committed_service.pull()
