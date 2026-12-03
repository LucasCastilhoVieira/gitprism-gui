"""Interactive rebase service (real repositories)."""

from __future__ import annotations

from pathlib import Path

import pytest

from gitprism.git.integration import IntegrationService, Operation, OutcomeKind
from gitprism.git.rebase import (
    MSG_ALL_DROPPED,
    MSG_FIRST_SQUASH,
    RebaseAction,
    RebaseError,
    RebaseService,
    RebaseStep,
    build_todo,
    parse_log,
    plan_problem,
)
from gitprism.git.runner import GitRunner
from tests.conftest import GIT, commit_file, git, init_repo


def rebase_for(repo: Path) -> RebaseService:
    return RebaseService(GitRunner(GIT, repo))


def subjects(repo: Path) -> list[str]:
    return git(repo, "log", "--format=%s", "--reverse").splitlines()


@pytest.fixture
def stack(committed_repo: Path) -> Path:
    """`inicial` plus three local commits: add b.txt, add c.txt, add d.txt."""
    for name in ("b.txt", "c.txt", "d.txt"):
        commit_file(committed_repo, name, f"{name}\n")
    return committed_repo


def steps_of(service: RebaseService, *actions: RebaseAction) -> list[RebaseStep]:
    commits = service.target().commits
    return [RebaseStep(c.full_hash, a) for c, a in zip(commits, actions, strict=True)]


P, R, E, S, F, D = (
    RebaseAction.PICK,
    RebaseAction.REWORD,
    RebaseAction.EDIT,
    RebaseAction.SQUASH,
    RebaseAction.FIXUP,
    RebaseAction.DROP,
)


def test_target_lists_local_commits_oldest_first(stack: Path) -> None:
    target = rebase_for(stack).target()
    assert [c.subject for c in target.commits] == ["inicial", "add b.txt", "add c.txt", "add d.txt"]
    assert target.base is None and not target.stopped_at_merge and not target.truncated
    assert target.head == git(stack, "rev-parse", "HEAD").strip()


def test_target_excludes_commits_already_on_a_remote(tracked: tuple[Path, Path]) -> None:
    work, _remote = tracked
    commit_file(work, "x.txt")
    commit_file(work, "y.txt")
    target = rebase_for(work).target()
    assert [c.subject for c in target.commits] == ["add x.txt", "add y.txt"]
    assert target.base == git(work, "rev-parse", "origin/main").strip()


def test_target_blocked_when_everything_is_published(tracked: tuple[Path, Path]) -> None:
    work, _remote = tracked
    with pytest.raises(RebaseError, match="enviados"):
        rebase_for(work).target()


def test_blocked_cases(stack: Path, tmp_path: Path) -> None:
    assert rebase_for(init_repo(tmp_path / "vazio")).block_reason() == (
        "O repositório ainda não tem commits."
    )
    (stack / "d.txt").write_text("sujo\n")
    assert "não commitadas" in (rebase_for(stack).block_reason() or "")
    git(stack, "checkout", "-q", "--", "d.txt")
    git(stack, "checkout", "-q", "--detach")
    assert "desanexado" in (rebase_for(stack).block_reason() or "")


def test_untracked_files_do_not_block(stack: Path) -> None:
    (stack / "novo.txt").write_text("n\n")
    assert rebase_for(stack).block_reason() is None


def test_target_stops_at_a_merge(committed_repo: Path) -> None:
    git(committed_repo, "switch", "-q", "-c", "f")
    commit_file(committed_repo, "f.txt")
    git(committed_repo, "switch", "-q", "main")
    commit_file(committed_repo, "m.txt")
    git(committed_repo, "merge", "-q", "--no-ff", "-m", "merge", "f")
    with pytest.raises(RebaseError, match="merge"):
        rebase_for(committed_repo).target()
    commit_file(committed_repo, "depois.txt")
    target = rebase_for(committed_repo).target()
    assert [c.subject for c in target.commits] == ["add depois.txt"]
    assert target.stopped_at_merge and target.base == git(
        committed_repo, "rev-parse", "HEAD~1"
    ).strip()


def test_target_truncates_long_chains(stack: Path) -> None:
    target = rebase_for(stack).target(limit=2)
    assert [c.subject for c in target.commits] == ["add c.txt", "add d.txt"]
    assert target.truncated and target.base == git(stack, "rev-parse", "HEAD~2").strip()


def test_reorder_commits(stack: Path) -> None:
    service = rebase_for(stack)
    target = service.target()
    plan = [RebaseStep(c.full_hash) for c in target.commits]
    plan[1], plan[2] = plan[2], plan[1]
    outcome = service.start(plan, target.head)
    assert outcome.kind is OutcomeKind.DONE
    assert subjects(stack) == ["inicial", "add c.txt", "add b.txt", "add d.txt"]
    assert git(stack, "status", "--porcelain") == ""
    assert not (stack / ".git" / "gitprism-rebase").exists()
    assert target.head[:7] in git(stack, "reflog", "--no-color")  # old tip is recoverable


def test_drop_commit(stack: Path) -> None:
    service = rebase_for(stack)
    head = service.target().head
    service.start(steps_of(service, P, D, P, P), head)
    assert subjects(stack) == ["inicial", "add c.txt", "add d.txt"]
    assert not (stack / "b.txt").exists() and (stack / "c.txt").exists()


def test_squash_joins_messages_and_fixup_drops_them(stack: Path) -> None:
    service = rebase_for(stack)
    head = service.target().head
    service.start(steps_of(service, P, P, S, F), head)
    assert subjects(stack) == ["inicial", "add b.txt"]
    body = git(stack, "log", "-1", "--format=%B")
    assert "add b.txt" in body and "add c.txt" in body and "add d.txt" not in body
    assert {p.name for p in stack.glob("*.txt")} == {"a.txt", "b.txt", "c.txt", "d.txt"}


def test_reword_keeps_the_message_exactly(stack: Path) -> None:
    service = rebase_for(stack)
    target = service.target()
    message = "feat: título novo\n\ncorpo com 'aspas', $VAR e `crase`\n# não é comentário"
    plan = [RebaseStep(c.full_hash) for c in target.commits]
    plan[2] = RebaseStep(plan[2].full_hash, R, message)
    outcome = service.start(plan, target.head)
    assert outcome.kind is OutcomeKind.DONE
    assert git(stack, "log", "--format=%B", "-1", "HEAD~1").strip() == message
    assert subjects(stack)[-1] == "add d.txt" and subjects(stack)[1] == "add b.txt"


def test_edit_pauses_then_amend_and_continue(stack: Path) -> None:
    service = rebase_for(stack)
    head = service.target().head
    outcome = service.start(steps_of(service, P, E, P, P), head)
    assert outcome.kind is OutcomeKind.PAUSED
    integration = IntegrationService(GitRunner(GIT, stack))
    assert integration.in_progress() is Operation.REBASE
    assert git(stack, "log", "-1", "--format=%s").strip() == "add b.txt"
    (stack / "extra.txt").write_text("extra\n")
    git(stack, "add", "extra.txt")
    git(stack, "commit", "-q", "--amend", "-m", "b editado")
    done = integration.continue_operation()
    assert done.kind is OutcomeKind.DONE and integration.in_progress() is None
    assert subjects(stack) == ["inicial", "b editado", "add c.txt", "add d.txt"]
    assert (stack / "extra.txt").exists() and not (stack / ".git" / "gitprism-rebase").exists()


def test_conflict_then_abort_restores_the_branch(stack: Path) -> None:
    (stack / "a.txt").write_text("um\ndois\n")
    git(stack, "commit", "-qam", "dois")
    (stack / "a.txt").write_text("um\ndois\ntres\n")
    git(stack, "commit", "-qam", "tres")
    service = rebase_for(stack)
    head = service.target().head
    plan = list(service.target().commits)
    steps = [RebaseStep(c.full_hash) for c in plan]
    steps[-2], steps[-1] = steps[-1], steps[-2]  # "tres" before "dois" conflicts
    outcome = service.start(steps, head)
    assert outcome.kind is OutcomeKind.CONFLICTS
    integration = IntegrationService(GitRunner(GIT, stack))
    assert integration.in_progress() is Operation.REBASE
    with pytest.raises(Exception, match="conflito"):
        integration.continue_operation()
    integration.abort_operation()
    assert integration.in_progress() is None
    assert git(stack, "rev-parse", "HEAD").strip() == head
    assert not (stack / ".git" / "gitprism-rebase").exists()


def test_start_refuses_stale_head_and_foreign_plans(stack: Path) -> None:
    service = rebase_for(stack)
    target = service.target()
    plan = steps_of(service, P, D, P, P)
    with pytest.raises(RebaseError, match="mudou"):
        service.start(plan, "0" * 40)
    with pytest.raises(RebaseError, match="plano"):
        service.start(plan[:-1], target.head)
    with pytest.raises(RebaseError, match="plano"):
        service.start([*plan[:-1], RebaseStep("f" * 40)], target.head)
    with pytest.raises(RebaseError, match="Nada a fazer"):
        service.start(steps_of(service, P, P, P, P), target.head)
    assert git(stack, "rev-parse", "HEAD").strip() == target.head


def test_plan_problem_rules() -> None:
    def step(action: RebaseAction, message: str = "") -> RebaseStep:
        return RebaseStep("a" * 40, action, message)

    assert plan_problem([step(D), step(D)]) == MSG_ALL_DROPPED
    assert plan_problem([step(S), step(P)]) == MSG_FIRST_SQUASH
    assert plan_problem([step(D), step(F), step(P)]) == MSG_FIRST_SQUASH
    assert "vazia" in (plan_problem([step(R, "  "), step(P)]) or "")
    assert plan_problem([step(P), step(S), step(D)]) is None


def test_build_todo_quotes_message_paths() -> None:
    steps = [RebaseStep("a" * 40, R, "x"), RebaseStep("b" * 40, S), RebaseStep("c" * 40, D)]
    todo = build_todo(steps, {"a" * 40: "/var/com espaço/m'1"}, "/usr/bin/git")
    assert todo.splitlines() == [
        "pick " + "a" * 40,
        "exec /usr/bin/git commit --amend --quiet -F '/var/com espaço/m'\"'\"'1'",
        "squash " + "b" * 40,
        "drop " + "c" * 40,
    ]


def test_parse_log_keeps_multiline_messages() -> None:
    out = "h1\x1fp1 p2\x1fassunto\n\ncorpo\n\0h2\x1f\x1fraiz\n\0"
    assert parse_log(out) == {"h1": (("p1", "p2"), "assunto\n\ncorpo"), "h2": ((), "raiz")}


def test_service_never_passes_forbidden_flags() -> None:
    source = (Path(__file__).parents[1] / "src/gitprism/git/rebase.py").read_text("utf-8")
    for forbidden in ('"--force"', '"--no-verify"', '"reset"', '"-f"', "--hard"):
        assert forbidden not in source, forbidden


def test_hook_failure_on_reword_leaves_a_resumable_rebase(stack: Path) -> None:
    hook = stack / ".git" / "hooks" / "commit-msg"
    hook.write_text("#!/bin/sh\ngrep -q PROIBIDO \"$1\" && exit 1\nexit 0\n")
    hook.chmod(0o755)
    service = rebase_for(stack)
    target = service.target()
    plan = [RebaseStep(c.full_hash) for c in target.commits]
    plan[1] = RebaseStep(plan[1].full_hash, R, "PROIBIDO")
    outcome = service.start(plan, target.head)
    assert outcome.kind is OutcomeKind.PAUSED
    IntegrationService(GitRunner(GIT, stack)).abort_operation()
    assert git(stack, "rev-parse", "HEAD").strip() == target.head


def test_works_in_a_path_with_spaces_and_accents(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "Área de trabalho" / "repo 'x'")
    for name in ("a", "b", "c"):
        commit_file(repo, f"{name}.txt")
    service = rebase_for(repo)
    target = service.target()
    plan = [RebaseStep(c.full_hash) for c in target.commits]
    plan[0], plan[1] = plan[1], plan[0]
    plan[2] = RebaseStep(plan[2].full_hash, R, "acentuação: ç ã é")
    assert service.start(plan, target.head).kind is OutcomeKind.DONE
    assert subjects(repo) == ["add b.txt", "add a.txt", "acentuação: ç ã é"]
