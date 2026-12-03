"""Stash: save, list, show, apply, pop and drop. No UI dependency."""

from __future__ import annotations

import re
from dataclasses import dataclass

from gitprism.git.errors import GitCommandError, GitPrismError
from gitprism.git.models import DiffResult
from gitprism.git.runner import GitRunner
from gitprism.git.service import build_diff_result, parse_status

_FIELD_SEP = "\x1f"
_REF_RE = re.compile(r"stash@\{\d{1,6}\}")
MSG_NOTHING = "Não há alterações para guardar."
MSG_CONFLICT = (
    "As alterações guardadas entraram em conflito com os arquivos atuais. "
    "Resolva os conflitos na aba Alterações; o stash não foi removido."
)
MSG_INVALID_REF = "Referência de stash inválida"


class StashError(GitPrismError):
    """A stash operation was refused."""


@dataclass(frozen=True)
class StashEntry:
    ref: str  # stash@{N}
    full_hash: str
    relative_date: str
    message: str


def parse_stash_list(output: str) -> list[StashEntry]:
    entries: list[StashEntry] = []
    for record in output.split("\0"):
        record = record.strip("\n")
        if not record:
            continue
        fields = record.split(_FIELD_SEP, 3)
        if len(fields) == 4 and _REF_RE.fullmatch(fields[0]):
            entries.append(StashEntry(*fields))
    return entries


def _check_ref(ref: str) -> None:
    if _REF_RE.fullmatch(ref) is None:
        raise StashError(MSG_INVALID_REF)


class StashService:
    def __init__(self, runner: GitRunner) -> None:
        self._runner = runner

    def list(self) -> list[StashEntry]:
        fmt = _FIELD_SEP.join(["%gd", "%H", "%ar", "%gs"])
        result = self._runner.run(["stash", "list", "-z", f"--format={fmt}"])
        return parse_stash_list(result.stdout)

    def has_changes(self, *, include_untracked: bool) -> bool:
        output = self._runner.run(
            ["status", "--porcelain=v1", "-z", "--branch", "--untracked-files=all"]
        ).stdout
        snapshot = parse_status(output)
        if snapshot.staged or snapshot.unstaged:
            return True
        return include_untracked and bool(snapshot.untracked)

    def save(self, message: str = "", *, include_untracked: bool = False) -> str:
        """`git stash push`; returns the new entry ref."""
        if not self.has_changes(include_untracked=include_untracked):
            raise StashError(MSG_NOTHING)
        args = ["stash", "push"]
        if include_untracked:
            args.append("--include-untracked")
        if message.strip():
            args.append(f"--message={message.strip()}")
        # With literal pathspecs `stash -u` saves untracked files but leaves them on
        # disk. No user path is passed here, so turning it off is safe.
        self._runner.run(args, env={"GIT_LITERAL_PATHSPECS": "0"})
        return "stash@{0}"

    def show(self, ref: str) -> DiffResult:
        _check_ref(ref)
        result = self._runner.run(["stash", "show", "--patch", "--no-color", "--no-ext-diff", ref])
        return build_diff_result(result.stdout)

    def apply(self, ref: str, *, remove: bool) -> bool:
        """Apply (or pop) `ref`. Returns False when it stopped on conflicts."""
        _check_ref(ref)
        command = "pop" if remove else "apply"
        result = self._runner.run(["stash", command, ref], ok_codes=(0, 1))
        if result.returncode == 0:
            return True
        status = self._runner.run(["status", "--porcelain=v1", "-z"]).stdout
        if parse_status(status).conflicts:
            return False
        raise GitCommandError(result.stderr.strip() or "Falha ao aplicar o stash", 1)

    def drop(self, ref: str) -> None:
        _check_ref(ref)
        self._runner.run(["stash", "drop", ref])
