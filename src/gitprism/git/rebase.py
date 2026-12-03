"""Interactive rebase (reorder, reword, edit, squash, fixup, drop) of local commits.

Only commits that are not on any remote branch can be rewritten: rewriting a
published commit would need `push --force`, which gitprism never uses. The
todo list is written by gitprism itself and handed to git through
`GIT_SEQUENCE_EDITOR`, so no editor ever opens. Hooks always run; the old
commits stay in the reflog (and in `ORIG_HEAD`).

Rewording is done with an `exec git commit --amend -F <file>` line after the
pick, which keeps the message exactly as typed.
"""

from __future__ import annotations

import shlex
import shutil
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from gitprism.git.errors import GitCommandError, GitPrismError
from gitprism.git.integration import (
    REBASE_SCRATCH,
    IntegrationService,
    Operation,
    Outcome,
    OutcomeKind,
)
from gitprism.git.runner import REMOTE_TIMEOUT, GitRunner
from gitprism.git.service import parse_status

MAX_REBASE_COMMITS = 100
_FIELD_SEP = "\x1f"

MSG_NO_COMMITS = "O repositório ainda não tem commits."
MSG_IN_PROGRESS = (
    "Há uma operação em andamento (merge, cherry-pick, revert ou rebase): "
    "termine ou aborte antes."
)
MSG_DETACHED = "HEAD desanexado: troque para uma branch antes do rebase."
MSG_DIRTY = (
    "Há alterações não commitadas (staged ou não staged). "
    "Faça commit, descarte ou guarde (stash) antes do rebase."
)
MSG_NO_LOCAL = (
    "Não há commits locais para reescrever: todos os commits da branch já foram "
    "enviados a um remote. Reescrevê-los exigiria push com --force, que o gitprism não usa."
)
MSG_MERGE_HEAD = "O commit mais recente é um merge: rebase de merges não é suportado."
MSG_CHANGED = "A branch mudou desde que você abriu a janela. Abra de novo."
MSG_BAD_PLAN = "O plano não corresponde aos commits locais atuais. Abra a janela de novo."
MSG_FIRST_SQUASH = (
    "O primeiro commit que fica não pode ser squash ou fixup: não há commit anterior "
    "para juntar com ele."
)
MSG_NOTHING = "Nada a fazer: o plano é igual ao histórico atual."
MSG_EMPTY_REWORD = "A mensagem do commit {short} não pode ficar vazia."
MSG_ALL_DROPPED = "Todos os commits estão marcados para descartar."
MSG_CONFLICT = "O rebase parou em um conflito: resolva e clique em Continuar, ou aborte"
MSG_PAUSED = (
    "Rebase parado em um commit marcado para edição: altere o que precisar "
    "(Corrigir último commit, ou novos commits) e clique em Continuar"
)


class RebaseError(GitPrismError):
    """The interactive rebase cannot start or the plan is invalid."""


class RebaseAction(Enum):
    PICK = "pick"
    REWORD = "reword"
    EDIT = "edit"
    SQUASH = "squash"
    FIXUP = "fixup"
    DROP = "drop"

    @property
    def label(self) -> str:
        return {
            "pick": "Manter",
            "reword": "Mudar mensagem",
            "edit": "Parar para editar",
            "squash": "Juntar (squash)",
            "fixup": "Juntar sem a mensagem (fixup)",
            "drop": "Descartar",
        }[self.value]


@dataclass(frozen=True)
class RebaseCommit:
    full_hash: str
    message: str

    @property
    def short_hash(self) -> str:
        return self.full_hash[:7]

    @property
    def subject(self) -> str:
        return self.message.splitlines()[0] if self.message else ""


@dataclass(frozen=True)
class RebaseStep:
    """One line of the plan. `message` is only used by `REWORD`."""

    full_hash: str
    action: RebaseAction = RebaseAction.PICK
    message: str = ""


@dataclass(frozen=True)
class RebaseTarget:
    """The local commits that can be rewritten, oldest first."""

    head: str
    commits: tuple[RebaseCommit, ...]
    base: str | None  # parent of the oldest commit; None = it is the root commit
    stopped_at_merge: bool
    truncated: bool


def parse_log(output: str) -> dict[str, tuple[tuple[str, ...], str]]:
    """Output of `log -z --format=%H<US>%P<US>%B` as {hash: (parents, message)}."""
    commits: dict[str, tuple[tuple[str, ...], str]] = {}
    for record in output.split("\0"):
        record = record.strip("\n")
        if not record:
            continue
        fields = record.split(_FIELD_SEP, 2)
        if len(fields) == 3:
            commits[fields[0]] = (tuple(fields[1].split()), fields[2].strip())
    return commits


def plan_problem(steps: list[RebaseStep]) -> str | None:
    """Why the plan cannot run (None = valid). Pure, so the dialog can use it live."""
    kept = [step for step in steps if step.action is not RebaseAction.DROP]
    if not kept:
        return MSG_ALL_DROPPED
    if kept[0].action in (RebaseAction.SQUASH, RebaseAction.FIXUP):
        return MSG_FIRST_SQUASH
    for step in steps:
        if step.action is RebaseAction.REWORD and not step.message.strip():
            return MSG_EMPTY_REWORD.format(short=step.full_hash[:7])
    return None


def build_todo(steps: list[RebaseStep], message_files: dict[str, str], git: str = "git") -> str:
    """The text of `git-rebase-todo`. `message_files` maps a reworded hash to a file path."""
    lines: list[str] = []
    for step in steps:
        if step.action is RebaseAction.REWORD:
            lines.append(f"pick {step.full_hash}")
            path = shlex.quote(message_files[step.full_hash])
            lines.append(f"exec {shlex.quote(git)} commit --amend --quiet -F {path}")
        else:
            lines.append(f"{step.action.value} {step.full_hash}")
    return "\n".join(lines) + "\n"


class RebaseService:
    def __init__(self, runner: GitRunner) -> None:
        self._runner = runner
        self._integration = IntegrationService(runner)

    def _has_commits(self) -> bool:
        head = self._runner.run(["rev-parse", "--verify", "--quiet", "HEAD"], ok_codes=(0, 1))
        return head.returncode == 0

    def block_reason(self) -> str | None:
        """Why a rebase cannot start now (None = allowed)."""
        if not self._has_commits():
            return MSG_NO_COMMITS
        if self._integration.in_progress() is not None:
            return MSG_IN_PROGRESS
        if not self._runner.run(["branch", "--show-current"]).stdout.strip():
            return MSG_DETACHED
        status = self._runner.run(
            ["status", "--porcelain=v1", "-z", "--branch", "--untracked-files=no"]
        ).stdout
        snapshot = parse_status(status)
        if snapshot.staged or snapshot.unstaged or snapshot.conflicts:
            return MSG_DIRTY
        return None

    def target(self, limit: int = MAX_REBASE_COMMITS) -> RebaseTarget:
        """The unpublished commits at the tip of the branch; raises when not allowed."""
        reason = self.block_reason()
        if reason is not None:
            raise RebaseError(reason)
        head = self._runner.run(["rev-parse", "HEAD"]).stdout.strip()
        fmt = _FIELD_SEP.join(["%H", "%P", "%B"])
        output = self._runner.run(
            [
                "log",
                "-z",
                f"--format={fmt}",
                "--topo-order",
                f"--max-count={limit + 1}",
                "HEAD",
                "--not",
                "--remotes",
                "--",
            ]
        ).stdout
        local = parse_log(output)
        chain: list[RebaseCommit] = []
        stopped = False
        current: str | None = head
        base: str | None = None
        while current is not None and current in local and len(chain) < limit:
            parents, message = local[current]
            if len(parents) > 1:
                stopped = True
                base = current
                break
            chain.append(RebaseCommit(current, message))
            base = parents[0] if parents else None
            current = base
        truncated = current is not None and current in local and not stopped
        if not chain:
            raise RebaseError(MSG_MERGE_HEAD if stopped else MSG_NO_LOCAL)
        return RebaseTarget(head, tuple(reversed(chain)), base, stopped, truncated)

    def start(self, steps: list[RebaseStep], expected_head: str) -> Outcome:
        """Run the plan. Conflicts and `edit` steps stop the rebase (see `Outcome`)."""
        target = self.target()
        if target.head != expected_head:
            raise RebaseError(MSG_CHANGED)
        original = [c.full_hash for c in target.commits]
        planned = [s.full_hash for s in steps]
        if sorted(planned) != sorted(original):
            raise RebaseError(MSG_BAD_PLAN)
        problem = plan_problem(steps)
        if problem is not None:
            raise RebaseError(problem)
        if planned == original and all(s.action is RebaseAction.PICK for s in steps):
            raise RebaseError(MSG_NOTHING)

        scratch = self._scratch_dir()
        shutil.rmtree(scratch, ignore_errors=True)
        scratch.mkdir(parents=True)
        message_files: dict[str, str] = {}
        for step in steps:
            if step.action is RebaseAction.REWORD:
                path = scratch / f"message-{step.full_hash}"
                path.write_text(step.message.strip() + "\n", encoding="utf-8")
                message_files[step.full_hash] = str(path)
        todo = scratch / "todo"
        todo.write_text(build_todo(steps, message_files, self._runner.binary), encoding="utf-8")

        args = ["rebase", "--interactive", "--no-autosquash"]
        args.extend(["--root"] if target.base is None else [target.base])
        env = {"GIT_SEQUENCE_EDITOR": f"cp {shlex.quote(str(todo))}"}
        result = self._runner.run(args, timeout=REMOTE_TIMEOUT, ok_codes=(0, 1, 128), env=env)
        return self._outcome(result.returncode, result.stdout, result.stderr, len(steps))

    def _outcome(self, returncode: int, stdout: str, stderr: str, count: int) -> Outcome:
        if self._integration.in_progress() is not Operation.REBASE:
            self._integration.remove_rebase_scratch()
            if returncode != 0:
                raise GitCommandError(
                    stderr.strip() or stdout.strip() or "Falha no rebase", returncode
                )
            return Outcome(OutcomeKind.DONE, f"Rebase concluído ({count} commit(s) no plano)")
        status = self._runner.run(["status", "--porcelain=v1", "-z", "--untracked-files=no"]).stdout
        if parse_status(status).conflicts:
            return Outcome(OutcomeKind.CONFLICTS, MSG_CONFLICT)
        if returncode == 0:
            return Outcome(OutcomeKind.PAUSED, MSG_PAUSED)
        detail = (stderr.strip() or stdout.strip()).splitlines()
        reason = detail[-1] if detail else "falha em um passo"
        message = f"O rebase parou: {reason}. Corrija e clique em Continuar, ou aborte"
        return Outcome(OutcomeKind.PAUSED, message)

    def _scratch_dir(self) -> Path:
        out = self._runner.run(["rev-parse", "--git-path", REBASE_SCRATCH]).stdout.strip()
        path = Path(out)
        return path if path.is_absolute() else self._runner.cwd / path
