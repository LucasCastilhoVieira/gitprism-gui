"""QA tests: independent validation against the spec (real repositories in tmp_path)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from gitprism.git.errors import (
    BranchExistsError,
    GitCommandError,
    GitTimeoutError,
    InvalidBranchNameError,
    NoRemoteError,
    NoUpstreamError,
)
from gitprism.git.models import Group
from gitprism.git.runner import GitRunner
from gitprism.git.service import GitService
from tests.conftest import GIT, clone, commit_file, git, init_repo, make_remote


@pytest.mark.parametrize(
    "name",
    [
        "a b.txt",
        "it's.txt",
        'q"uote.txt',
        "semi;colon.txt",
        "$(touch pwned).txt",
        "-rf",
        "-n",
        "nl\nname",
    ],
)
def test_qa_dangerous_filenames_stage_only_that_file(
    committed_repo: Path, committed_service: GitService, name: str
) -> None:
    (committed_repo / name).write_text("conteudo\n")
    (committed_repo / "outro.txt").write_text("outro\n")
    change = next(c for c in committed_service.status().changes if c.path == name)
    committed_service.stage(change)
    staged = git(committed_repo, "diff", "--cached", "--name-only", "-z").split("\0")
    assert [p for p in staged if p] == [name]
    assert not (committed_repo / "pwned").exists()
    # diff of untracked/staged files also treats the name as data
    assert (
        "conteudo"
        in committed_service.diff(
            next(c for c in committed_service.status().changes if c.group is Group.STAGED)
        ).text
    )


@pytest.mark.parametrize("name", [":(top)x.txt", ":x.txt", ":!x.txt"])
def test_qa_filename_starting_with_colon_is_literal(
    committed_repo: Path, committed_service: GitService, name: str
) -> None:
    """BUG-1: names starting with ':' are read by git as magic pathspecs.

    Spec edge 8/9 and CA-15: the path must be treated as literal data.
    """
    (committed_repo / name).write_text("1\n")
    change = next(c for c in committed_service.status().changes if c.path == name)
    committed_service.stage(change)
    staged = [
        p for p in git(committed_repo, "diff", "--cached", "--name-only", "-z").split("\0") if p
    ]
    assert staged == [name]


def test_qa_glob_like_names_do_not_stage_siblings(
    committed_repo: Path, committed_service: GitService
) -> None:
    for name in ("f[1].txt", "f1.txt", "g*.txt", "gx.txt"):
        (committed_repo / name).write_text(name)
    for wanted in ("f[1].txt", "g*.txt"):
        change = next(c for c in committed_service.status().changes if c.path == wanted)
        committed_service.stage(change)
    staged = sorted(
        p for p in git(committed_repo, "diff", "--cached", "--name-only", "-z").split("\0") if p
    )
    assert staged == ["f[1].txt", "g*.txt"]


def test_qa_unicode_filename_roundtrip(committed_repo: Path, committed_service: GitService) -> None:
    (committed_repo / "ação ü 日本.txt").write_text("1\n")
    change = next(c for c in committed_service.status().changes if c.group is Group.UNTRACKED)
    assert change.path == "ação ü 日本.txt"
    committed_service.stage(change)
    assert "ação ü 日本.txt" in git(
        committed_repo, "-c", "core.quotepath=off", "diff", "--cached", "--name-only"
    )


@pytest.mark.parametrize(
    "name",
    ["", "a b", "-x", "--help", "a..b", "a~1", "a^", "a:b", "x.lock", "a\tb", "a?b", "a*b", "a[b"],
)
def test_qa_invalid_branch_names_create_nothing(
    committed_repo: Path, committed_service: GitService, name: str
) -> None:
    before = git(committed_repo, "branch", "--format=%(refname)")
    with pytest.raises(InvalidBranchNameError):
        committed_service.create_branch(name)
    assert git(committed_repo, "branch", "--format=%(refname)") == before
    assert git(committed_repo, "branch", "--show-current").strip() == "main"


def test_qa_duplicate_branch_message(committed_repo: Path, committed_service: GitService) -> None:
    git(committed_repo, "branch", "dev")
    with pytest.raises(BranchExistsError, match="Branch já existe"):
        committed_service.create_branch("dev")
    assert git(committed_repo, "branch", "--show-current").strip() == "main"


def test_qa_create_branch_points_to_same_commit(
    committed_repo: Path, committed_service: GitService
) -> None:
    head = git(committed_repo, "rev-parse", "HEAD")
    committed_service.create_branch("feature/x")
    assert git(committed_repo, "branch", "--show-current").strip() == "feature/x"
    assert git(committed_repo, "rev-parse", "HEAD") == head


def test_qa_branches_sorted_and_current_flag(
    committed_repo: Path, committed_service: GitService
) -> None:
    for b in ("zeta", "alfa", "dev"):
        git(committed_repo, "branch", b)
    branches = committed_service.branches()
    assert [b.name for b in branches] == ["alfa", "dev", "main", "zeta"]
    assert [b.name for b in branches if b.current] == ["main"]


def test_qa_commit_message_literal(committed_repo: Path, committed_service: GitService) -> None:
    msg = 'a "b" $(whoami); `id`'
    (committed_repo / "n.txt").write_text("n")
    committed_service.stage(next(c for c in committed_service.status().changes))
    committed_service.commit(msg)
    assert git(committed_repo, "log", "-1", "--format=%s").rstrip("\n") == msg


def test_qa_commit_whitespace_message_does_not_call_git(
    committed_repo: Path, committed_service: GitService
) -> None:
    (committed_repo / "n.txt").write_text("n")
    committed_service.stage(next(c for c in committed_service.status().changes))
    for msg in ("", "   ", "\n\t \n"):
        with pytest.raises(GitCommandError, match="obrigatória"):
            committed_service.commit(msg)
    assert git(committed_repo, "rev-list", "--count", "HEAD").strip() == "1"


def test_qa_commit_never_skips_hooks_and_hook_without_stdin(
    committed_repo: Path, committed_service: GitService
) -> None:
    """A hook that reads stdin gets EOF (DEVNULL) and does not hang."""
    hook = committed_repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nread x\necho \"lido='$x'\" >&2\nexit 1\n")
    hook.chmod(0o755)
    (committed_repo / "n.txt").write_text("n")
    committed_service.stage(next(c for c in committed_service.status().changes))
    started = time.monotonic()
    with pytest.raises(GitCommandError) as exc:
        committed_service.commit("msg")
    assert time.monotonic() - started < 8
    assert "lido=''" in exc.value.message
    assert git(committed_repo, "rev-list", "--count", "HEAD").strip() == "1"


def test_qa_stderr_truncated_to_2000(committed_repo: Path, committed_service: GitService) -> None:
    hook = committed_repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nhead -c 10000 /dev/zero | tr '\\0' 'x' >&2\nexit 1\n")
    hook.chmod(0o755)
    (committed_repo / "n.txt").write_text("n")
    committed_service.stage(next(c for c in committed_service.status().changes))
    with pytest.raises(GitCommandError) as exc:
        committed_service.commit("msg")
    assert len(exc.value.message) <= 2001


def test_qa_index_lock_error_surfaced_and_lock_kept(
    committed_repo: Path, committed_service: GitService
) -> None:
    lock = committed_repo / ".git" / "index.lock"
    lock.write_text("")
    (committed_repo / "n.txt").write_text("n")
    change = next(c for c in committed_service.status().changes)
    with pytest.raises(GitCommandError, match="index.lock"):
        committed_service.stage(change)
    assert lock.exists()


def test_qa_local_timeout_kills_process(tmp_path: Path) -> None:
    fake = tmp_path / "fakegit"
    fake.write_text("#!/bin/sh\nsleep 30\n")
    fake.chmod(0o755)
    runner = GitRunner(str(fake), tmp_path)
    started = time.monotonic()
    with pytest.raises(GitTimeoutError, match="tempo limite"):
        runner.run(["status"], timeout=0.5)
    assert time.monotonic() - started < 5


def test_qa_runner_env_and_stdin(tmp_path: Path) -> None:
    fake = tmp_path / "fakegit"
    fake.write_text(
        '#!/bin/sh\necho "P=$GIT_TERMINAL_PROMPT L=$LC_ALL"\n'
        'if read x; then echo "STDIN"; else echo "EOF"; fi\n'
    )
    fake.chmod(0o755)
    out = GitRunner(str(fake), tmp_path).run([]).stdout
    assert "P=0 L=C" in out and "EOF" in out


def test_qa_status_unborn_and_log_message(service: GitService, repo: Path) -> None:
    (repo / "a.txt").write_text("a")
    snap = service.status()
    assert snap.has_commits is False and snap.branch == "main"
    assert service.log() == []


def test_qa_unstage_all_in_unborn_repo(service: GitService, repo: Path) -> None:
    (repo / "a.txt").write_text("a")
    (repo / "b.txt").write_text("b")
    service.stage_all()
    service.unstage_all(has_commits=False)
    assert git(repo, "diff", "--cached", "--name-only").strip() == ""
    assert (repo / "a.txt").read_text() == "a" and (repo / "b.txt").read_text() == "b"


def test_qa_mass_stage_unstage_preserves_content(
    committed_repo: Path, committed_service: GitService
) -> None:
    (committed_repo / "a.txt").write_text("mudou\n")
    (committed_repo / "new.txt").write_text("novo\n")
    committed_service.stage_all()
    assert len(committed_service.status().staged) == 2
    committed_service.unstage_all(has_commits=True)
    assert git(committed_repo, "diff", "--cached", "--name-only").strip() == ""
    assert (committed_repo / "a.txt").read_text() == "mudou\n"
    assert (committed_repo / "new.txt").read_text() == "novo\n"


def test_qa_diff_markup_is_literal(committed_repo: Path, committed_service: GitService) -> None:
    (committed_repo / "a.txt").write_text("[bold]x[/bold] [red]y\n")
    change = next(c for c in committed_service.status().changes)
    text = committed_service.diff(change).text
    assert "+[bold]x[/bold] [red]y" in text


def test_qa_diff_truncation_message(committed_repo: Path, committed_service: GitService) -> None:
    (committed_repo / "big.txt").write_text("\n".join(f"l{i}" for i in range(6000)) + "\n")
    change = next(c for c in committed_service.status().changes)
    result = committed_service.diff(change)
    assert result.omitted_lines > 0
    assert len(result.text.splitlines()) == 5000


def test_qa_conflict_status_marked(
    tmp_path: Path, committed_repo: Path, committed_service: GitService
) -> None:
    git(committed_repo, "switch", "-q", "-c", "other")
    (committed_repo / "a.txt").write_text("other\n")
    git(committed_repo, "commit", "-qam", "other")
    git(committed_repo, "switch", "-q", "main")
    (committed_repo / "a.txt").write_text("main\n")
    git(committed_repo, "commit", "-qam", "main")
    import subprocess

    subprocess.run([GIT, "merge", "other"], cwd=committed_repo, capture_output=True, check=False)
    changes = committed_service.status().changes
    assert [c.group for c in changes] == [Group.CONFLICT]


def test_qa_push_pull_error_paths(
    committed_repo: Path, committed_service: GitService, tmp_path: Path
) -> None:
    with pytest.raises(NoRemoteError, match="Nenhum remote configurado"):
        committed_service.push()
    with pytest.raises(NoRemoteError, match="Nenhum remote configurado"):
        committed_service.pull()
    make_remote(tmp_path, committed_repo)
    with pytest.raises(NoUpstreamError, match="Branch sem upstream"):
        committed_service.pull()
    with pytest.raises(NoUpstreamError):
        committed_service.push()  # nothing runs without confirmation
    assert git(committed_repo, "ls-remote", "origin").strip() == ""


def test_qa_push_set_upstream_without_origin(
    committed_repo: Path, committed_service: GitService, tmp_path: Path
) -> None:
    other = tmp_path / "other.git"
    git(tmp_path, "init", "-q", "--bare", str(other))
    git(committed_repo, "remote", "add", "upstream", str(other))
    with pytest.raises(NoRemoteError):
        committed_service.push(set_upstream=True)


def test_qa_pull_divergent_leaves_head_and_no_merge(
    tmp_path: Path, tracked: tuple[Path, Path], committed_service: GitService
) -> None:
    repo, remote = tracked
    other = clone(tmp_path, remote, "other")
    commit_file(other, "r.txt")
    git(other, "push", "-q")
    commit_file(repo, "l.txt")
    head = git(repo, "rev-parse", "HEAD")
    with pytest.raises(GitCommandError):
        committed_service.pull()
    assert git(repo, "rev-parse", "HEAD") == head
    assert not (repo / ".git" / "MERGE_HEAD").exists()
    assert not (repo / ".git" / "rebase-merge").exists()


def test_qa_push_rejected_remote_unchanged(
    tmp_path: Path, tracked: tuple[Path, Path], committed_service: GitService
) -> None:
    repo, remote = tracked
    other = clone(tmp_path, remote, "other")
    commit_file(other, "r.txt")
    git(other, "push", "-q")
    remote_head = git(remote, "rev-parse", "main")
    commit_file(repo, "l.txt")
    with pytest.raises(GitCommandError):
        committed_service.push()
    assert git(remote, "rev-parse", "main") == remote_head


def test_qa_https_auth_fails_without_prompt(
    committed_repo: Path, committed_service: GitService
) -> None:
    """No network/credentials: fails fast, without a prompt (GIT_TERMINAL_PROMPT=0)."""
    git(committed_repo, "remote", "add", "origin", "https://127.0.0.1:9/nope.git")
    git(committed_repo, "config", "branch.main.remote", "origin")
    git(committed_repo, "config", "branch.main.merge", "refs/heads/main")
    git(committed_repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    started = time.monotonic()
    with pytest.raises(GitCommandError):
        committed_service.push()
    assert time.monotonic() - started < 30


def test_qa_status_performance_1000_files(
    committed_repo: Path, committed_service: GitService
) -> None:
    for i in range(1000):
        (committed_repo / f"f{i}.txt").write_text(str(i))
    started = time.monotonic()
    snap = committed_service.status()
    assert len(snap.changes) == 1000
    assert time.monotonic() - started < 1.0


def test_qa_diff_latency_1000_lines(committed_repo: Path, committed_service: GitService) -> None:
    (committed_repo / "a.txt").write_text("\n".join(str(i) for i in range(1000)) + "\n")
    change = next(c for c in committed_service.status().changes)
    started = time.monotonic()
    committed_service.diff(change)
    assert time.monotonic() - started < 0.3


def test_qa_independent_repos_do_not_share_state(tmp_path: Path) -> None:
    a = init_repo(tmp_path / "a")
    b = init_repo(tmp_path / "b")
    (a / "only_a.txt").write_text("1")
    from gitprism.git.service import open_repository

    sa = open_repository(GitRunner(GIT, a))
    sb = open_repository(GitRunner(GIT, b))
    assert len(sa.status().changes) == 1
    assert sb.status().changes == ()
