"""Branch, tag and remote operations beyond the basics. No UI dependency.

Never uses `--force` or `-D`: deleting an unmerged branch is refused.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from gitprism.git.errors import BranchExistsError, GitCommandError, GitPrismError
from gitprism.git.runner import REMOTE_TIMEOUT, GitRunner
from gitprism.git.service import is_valid_commit_hash, validate_branch_name_syntax

MSG_CURRENT = "Não é possível apagar a branch atual: troque para outra antes."
MSG_UNMERGED = (
    "A branch {name} tem commits que não estão em nenhuma outra branch. "
    "O gitprism não força a exclusão (git branch -D)."
)
MSG_TAG_EXISTS = "Tag já existe"
MSG_TAG_INVALID = "Nome de tag inválido: {name}"
MSG_NO_REMOTES = "Nenhum remote configurado para buscar."
MSG_REMOTE_MISSING = "Branch remota não encontrada: {name}"
_UNMERGED_RE = re.compile(r"not fully merged", re.IGNORECASE)


class RefError(GitPrismError):
    """A branch or tag operation was refused."""


@dataclass(frozen=True)
class RemoteBranch:
    name: str  # e.g. "origin/feature/x"
    remote: str

    @property
    def short_name(self) -> str:
        """Name without the remote prefix (suggested local name)."""
        return self.name[len(self.remote) + 1 :]


def validate_tag_name_syntax(name: str) -> None:
    if not name or name.startswith("-") or any(ch.isspace() for ch in name):
        raise RefError(MSG_TAG_INVALID.format(name=name))


class RefService:
    """Branches (delete, rename, from remote, at a commit), tags and fetch."""

    def __init__(self, runner: GitRunner) -> None:
        self._runner = runner

    def _exists(self, ref: str) -> bool:
        result = self._runner.run(["rev-parse", "--verify", "--quiet", ref], ok_codes=(0, 1))
        return result.returncode == 0

    def _check_branch(self, name: str) -> None:
        validate_branch_name_syntax(name)
        result = self._runner.run(["check-ref-format", "--branch", name], ok_codes=(0, 1, 128))
        if result.returncode != 0:
            raise RefError(f"Nome de branch inválido: {name}")

    def _current(self) -> str:
        return self._runner.run(["branch", "--show-current"]).stdout.strip()

    def remotes(self) -> list[str]:
        return self._runner.run(["remote"]).stdout.split()

    def remote_branches(self) -> list[RemoteBranch]:
        remotes = self.remotes()
        output = self._runner.run(
            ["for-each-ref", "--sort=refname", "--format=%(refname:short)", "refs/remotes"]
        ).stdout
        result: list[RemoteBranch] = []
        for name in output.splitlines():
            remote = next((r for r in remotes if name.startswith(f"{r}/")), None)
            if remote is None or name == f"{remote}/HEAD":
                continue
            result.append(RemoteBranch(name, remote))
        return result

    def fetch(self) -> str:
        """`git fetch --all` (no prune: remote-tracking branches are kept)."""
        if not self.remotes():
            raise RefError(MSG_NO_REMOTES)
        result = self._runner.run(["fetch", "--all"], timeout=REMOTE_TIMEOUT)
        return (result.stderr or result.stdout).strip()

    def checkout_remote(self, remote_branch: str, local_name: str) -> None:
        """Create `local_name` tracking `remote_branch` and switch to it."""
        self._check_branch(local_name)
        ref = f"refs/remotes/{remote_branch}"
        validate_branch_name_syntax(remote_branch)
        if not self._exists(ref):
            raise RefError(MSG_REMOTE_MISSING.format(name=remote_branch))
        if self._exists(f"refs/heads/{local_name}"):
            raise BranchExistsError("Branch já existe")
        self._runner.run(["switch", "--create", local_name, "--track", remote_branch])

    def delete_branch(self, name: str) -> None:
        validate_branch_name_syntax(name)
        if name == self._current():
            raise RefError(MSG_CURRENT)
        result = self._runner.run(["branch", "--delete", name], ok_codes=(0, 1))
        if result.returncode != 0:
            if _UNMERGED_RE.search(result.stderr):
                raise RefError(MSG_UNMERGED.format(name=name))
            raise GitCommandError(result.stderr.strip() or "Falha ao apagar a branch", 1)

    def rename_branch(self, old: str, new: str) -> None:
        validate_branch_name_syntax(old)
        self._check_branch(new)
        if self._exists(f"refs/heads/{new}"):
            raise BranchExistsError("Branch já existe")
        self._runner.run(["branch", "--move", old, new])

    def create_branch_at(self, name: str, commit_hash: str, *, switch: bool) -> None:
        if not is_valid_commit_hash(commit_hash):
            raise GitCommandError("Hash de commit inválido")
        self._check_branch(name)
        if self._exists(f"refs/heads/{name}"):
            raise BranchExistsError("Branch já existe")
        if switch:
            self._runner.run(["switch", "--create", name, commit_hash])
        else:
            self._runner.run(["branch", name, commit_hash])

    def create_tag(self, name: str, commit_hash: str, message: str = "") -> None:
        """Lightweight tag, or annotated when `message` is given."""
        if not is_valid_commit_hash(commit_hash):
            raise GitCommandError("Hash de commit inválido")
        validate_tag_name_syntax(name)
        valid = self._runner.run(["check-ref-format", f"refs/tags/{name}"], ok_codes=(0, 1))
        if valid.returncode != 0:
            raise RefError(MSG_TAG_INVALID.format(name=name))
        if self._exists(f"refs/tags/{name}"):
            raise RefError(MSG_TAG_EXISTS)
        if message.strip():
            self._runner.run(["tag", "--annotate", f"--message={message}", name, commit_hash])
        else:
            self._runner.run(["tag", name, commit_hash])
