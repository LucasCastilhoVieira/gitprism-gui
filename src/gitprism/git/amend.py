"""Fix the last commit (`git commit --amend`): new message and/or the staged changes.

Only a local, non-merge HEAD can be amended: amending a commit that is already
on a remote would need `push --force`, which gitprism never uses. Hooks always
run. The replaced commit stays in the reflog.
"""

from __future__ import annotations

from dataclasses import dataclass

from gitprism.git.errors import GitCommandError, GitPrismError
from gitprism.git.integration import IntegrationService, Operation
from gitprism.git.runner import REMOTE_TIMEOUT, GitRunner

_FIELD_SEP = "\x1f"

MSG_NO_COMMITS = "O repositório ainda não tem commits."
MSG_IN_PROGRESS = (
    "Há uma operação em andamento (merge, cherry-pick ou revert): termine ou aborte antes."
)
MSG_MERGE = "O último commit é um merge: corrigi-lo aqui não é suportado."
MSG_PUBLISHED = (
    "O último commit já foi enviado ao remote. Corrigi-lo exigiria push com --force, "
    "que o gitprism não usa. Faça um commit novo ou use “Reverter commit” no histórico."
)
MSG_CHANGED = "O último commit mudou desde que você abriu a janela. Abra de novo."
MSG_EMPTY_MESSAGE = "A mensagem de commit é obrigatória"


class AmendError(GitPrismError):
    """The last commit cannot be amended."""


@dataclass(frozen=True)
class AmendTarget:
    full_hash: str
    message: str
    staged: tuple[str, ...]  # paths that will be added to the commit

    @property
    def short_hash(self) -> str:
        return self.full_hash[:7]

    @property
    def subject(self) -> str:
        return self.message.splitlines()[0] if self.message else ""


class AmendService:
    def __init__(self, runner: GitRunner) -> None:
        self._runner = runner
        self._integration = IntegrationService(runner)

    def block_reason(self) -> str | None:
        """Why HEAD cannot be amended (None = allowed)."""
        head = self._runner.run(["rev-parse", "--verify", "--quiet", "HEAD"], ok_codes=(0, 1))
        if head.returncode != 0:
            return MSG_NO_COMMITS
        running = self._integration.in_progress()
        # A rebase stopped on an `edit` step is exactly when amending HEAD is wanted.
        if running is not None and running is not Operation.REBASE:
            return MSG_IN_PROGRESS
        line = self._runner.run(["rev-list", "--parents", "--max-count=1", "HEAD", "--"]).stdout
        if len(line.split()) - 1 > 1:
            return MSG_MERGE
        if self._runner.run(["branch", "--remotes", "--contains", "HEAD"]).stdout.strip():
            return MSG_PUBLISHED
        return None

    def target(self) -> AmendTarget:
        """The commit that would be replaced; raises `AmendError` when not allowed."""
        reason = self.block_reason()
        if reason is not None:
            raise AmendError(reason)
        out = self._runner.run(["log", "-1", f"--format=%H{_FIELD_SEP}%B", "HEAD", "--"]).stdout
        full_hash, _, message = out.partition(_FIELD_SEP)
        names = self._runner.run(["diff", "--cached", "--name-only", "-z", "--"]).stdout
        staged = tuple(path for path in names.split("\0") if path)
        return AmendTarget(full_hash.strip(), message.strip(), staged)

    def amend(self, message: str, expected_hash: str) -> str:
        """Replace HEAD with a commit holding `message` plus the staged changes."""
        if not message.strip():
            raise GitCommandError(MSG_EMPTY_MESSAGE)
        if self.target().full_hash != expected_hash:
            raise AmendError(MSG_CHANGED)
        self._runner.run(["commit", "--amend", "-m", message], timeout=REMOTE_TIMEOUT)
        return self._runner.run(["rev-parse", "--short", "HEAD"]).stdout.strip()
