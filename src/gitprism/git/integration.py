"""Cherry-pick, merge with preview and in-progress operations. No UI dependency.

Rules: never `--force`, `--no-verify` or `--amend`; branch names are
validated and passed as `refs/heads/<name>`; paths go after `--`.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from gitprism.git.errors import GitCommandError, GitPrismError
from gitprism.git.models import DiffResult, FileStat, StatusSnapshot
from gitprism.git.runner import REMOTE_TIMEOUT, GitRunner
from gitprism.git.service import (
    build_diff_result,
    is_valid_commit_hash,
    merge_file_stats,
    parse_name_status,
    parse_numstat,
    parse_status,
    validate_branch_name_syntax,
)

MAX_PICK_COMMITS = 500
REBASE_SCRATCH = "gitprism-rebase"
_FIELD_SEP = "\x1f"
_TREE_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")

MSG_DIRTY = (
    "Há alterações não commitadas (staged ou não staged). "
    "Faça commit, descarte ou guarde (stash) antes de continuar."
)
MSG_IN_PROGRESS = "Já existe uma operação em andamento: continue ou aborte primeiro."
MSG_DETACHED = "HEAD desanexado: troque para uma branch antes do merge."
MSG_NO_COMMITS = "Nenhum commit selecionado."
MSG_MERGE_COMMIT = "Commit de merge na seleção ({short}): cherry-pick de merge não é suportado."
MSG_SAME_BRANCH = "Escolha uma branch diferente da atual."
MSG_UNRESOLVED = "Ainda há {n} arquivo(s) em conflito. Resolva e marque como resolvido (Stage)."
MSG_NO_FILES = "Nenhum arquivo marcado."
MSG_CONFLICT_SELECTED = "Arquivo com conflito não pode entrar no merge parcial: {path}"
MSG_REBASE_PAUSED = (
    "Rebase parado em um commit marcado para edição: altere o que precisar "
    "(Corrigir último commit, ou novos commits) e clique em Continuar"
)
MSG_UNKNOWN_FILE = "Arquivo fora da prévia do merge: {path}"


class IntegrationError(GitPrismError):
    """A cherry-pick/merge precondition is not met."""


class Operation(Enum):
    MERGE = "merge"
    CHERRY_PICK = "cherry-pick"
    REVERT = "revert"
    REBASE = "rebase"

    @property
    def label(self) -> str:
        labels = {
            "merge": "Merge",
            "cherry-pick": "Cherry-pick",
            "revert": "Revert",
            "rebase": "Rebase",
        }
        return labels[self.value]


@dataclass(frozen=True)
class PickCommit:
    full_hash: str
    parents: int
    author: str
    relative_date: str
    subject: str

    @property
    def short_hash(self) -> str:
        return self.full_hash[:7]


@dataclass(frozen=True)
class MergePreview:
    source: str
    target: str
    already_merged: bool
    tree: str | None
    files: tuple[FileStat, ...]
    conflicts: frozenset[str]

    @property
    def has_conflicts(self) -> bool:
        return bool(self.conflicts)


class OutcomeKind(Enum):
    DONE = "done"
    CONFLICTS = "conflicts"
    PAUSED = "paused"  # a rebase stopped on purpose (an `edit` step), not on conflicts


@dataclass(frozen=True)
class Outcome:
    kind: OutcomeKind
    message: str


def parse_pick_log(output: str) -> list[PickCommit]:
    commits: list[PickCommit] = []
    for record in output.split("\0"):
        record = record.strip("\n")
        if not record:
            continue
        fields = record.split(_FIELD_SEP, 4)
        if len(fields) != 5:
            continue
        full_hash, parents, author, relative, subject = fields
        commits.append(PickCommit(full_hash, len(parents.split()), author, relative, subject))
    return commits


def parse_merge_tree(output: str) -> tuple[str, frozenset[str]]:
    """Output of `merge-tree --write-tree --name-only --no-messages -z`: (tree, conflicts)."""
    parts = [p for p in output.split("\0") if p]
    if not parts or _TREE_RE.fullmatch(parts[0].strip()) is None:
        raise GitCommandError("Saída inesperada do git merge-tree")
    return parts[0].strip(), frozenset(parts[1:])


def _ref(branch: str) -> str:
    validate_branch_name_syntax(branch)
    return f"refs/heads/{branch}"


def _check_paths(paths: tuple[str, ...] | list[str]) -> None:
    for path in paths:
        if not path or "\0" in path:
            raise GitCommandError("Caminho de arquivo inválido")


class IntegrationService:
    """Operations that bring commits from another branch."""

    def __init__(self, runner: GitRunner) -> None:
        self._runner = runner

    def _git_path(self, name: str) -> Path:
        out = self._runner.run(["rev-parse", "--git-path", name]).stdout.strip()
        path = Path(out)
        return path if path.is_absolute() else self._runner.cwd / path

    def in_progress(self) -> Operation | None:
        """Merge, cherry-pick, revert or rebase stopped waiting for the user."""
        # A rebase also leaves CHERRY_PICK_HEAD behind on conflicts, so it is checked first.
        if (
            self._git_path("rebase-merge").is_dir()
            or self._git_path("rebase-apply/rebasing").exists()
        ):
            return Operation.REBASE
        if self._git_path("MERGE_HEAD").exists():
            return Operation.MERGE
        if self._git_path("CHERRY_PICK_HEAD").exists():
            return Operation.CHERRY_PICK
        if self._git_path("REVERT_HEAD").exists():
            return Operation.REVERT
        return None

    def remove_rebase_scratch(self) -> None:
        """Delete the todo and message files written for an interactive rebase."""
        scratch = self._git_path(REBASE_SCRATCH)
        if scratch.is_dir() and self.in_progress() is not Operation.REBASE:
            shutil.rmtree(scratch, ignore_errors=True)

    def _status(self) -> StatusSnapshot:
        output = self._runner.run(
            ["status", "--porcelain=v1", "-z", "--branch", "--untracked-files=no"]
        ).stdout
        return parse_status(output)

    def _require_ready(self) -> StatusSnapshot:
        """No operation in progress and no staged/unstaged/conflicted changes."""
        if self.in_progress() is not None:
            raise IntegrationError(MSG_IN_PROGRESS)
        snapshot = self._status()
        if snapshot.staged or snapshot.unstaged or snapshot.conflicts:
            raise IntegrationError(MSG_DIRTY)
        return snapshot

    def _current_branch(self) -> str | None:
        name = self._runner.run(["branch", "--show-current"]).stdout.strip()
        return name or None

    def pick_candidates(self, source: str, target: str) -> list[PickCommit]:
        """Commits of `source` that are not in `target`, newest first."""
        fmt = _FIELD_SEP.join(["%H", "%P", "%an", "%ar", "%s"])
        args = [
            "log",
            "-z",
            f"--max-count={MAX_PICK_COMMITS}",
            f"--format={fmt}",
            f"{_ref(target)}..{_ref(source)}",
            "--",
        ]
        return parse_pick_log(self._runner.run(args).stdout)

    def cherry_pick(self, target: str, commits: list[PickCommit]) -> Outcome:
        """Switch to `target` (if needed) and apply `commits` oldest first."""
        if not commits:
            raise IntegrationError(MSG_NO_COMMITS)
        for commit in commits:
            if not is_valid_commit_hash(commit.full_hash):
                raise GitCommandError("Hash de commit inválido")
            if commit.parents > 1:
                raise IntegrationError(MSG_MERGE_COMMIT.format(short=commit.short_hash))
        ref = _ref(target)
        self._require_ready()
        if self._current_branch() != target:
            self._runner.run(["rev-parse", "--verify", "--quiet", ref])
            self._runner.run(["switch", target])
        hashes = [c.full_hash for c in commits]
        result = self._runner.run(["cherry-pick", *hashes], timeout=REMOTE_TIMEOUT, ok_codes=(0, 1))
        if result.returncode == 0:
            return Outcome(OutcomeKind.DONE, f"{len(hashes)} commit(s) aplicados em {target}")
        if self.in_progress() is Operation.CHERRY_PICK:
            return Outcome(OutcomeKind.CONFLICTS, "Cherry-pick parou em um conflito")
        raise GitCommandError(result.stderr.strip() or "Falha no cherry-pick", 1)

    def revert(self, commit_hash: str, *, merge: bool) -> Outcome:
        """New commit undoing `commit_hash` (a merge is reverted against its first parent)."""
        if not is_valid_commit_hash(commit_hash):
            raise GitCommandError("Hash de commit inválido")
        self._require_ready()
        args = ["revert", "--no-edit", *(["--mainline=1"] if merge else []), commit_hash]
        result = self._runner.run(args, timeout=REMOTE_TIMEOUT, ok_codes=(0, 1))
        if result.returncode == 0:
            return Outcome(OutcomeKind.DONE, f"Commit {commit_hash[:7]} revertido")
        if self.in_progress() is Operation.REVERT:
            return Outcome(OutcomeKind.CONFLICTS, "Revert parou em um conflito")
        raise GitCommandError(result.stderr.strip() or "Falha no revert", 1)

    def merge_preview(self, source: str) -> MergePreview:
        """Simulate merging `source` into the current branch without touching the repository."""
        target = self._current_branch()
        if target is None:
            raise IntegrationError(MSG_DETACHED)
        if source == target:
            raise IntegrationError(MSG_SAME_BRANCH)
        ref = _ref(source)
        self._runner.run(["rev-parse", "--verify", "--quiet", ref])
        merged = self._runner.run(["merge-base", "--is-ancestor", ref, "HEAD"], ok_codes=(0, 1))
        if merged.returncode == 0:
            return MergePreview(source, target, True, None, (), frozenset())
        output = self._runner.run(
            ["merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", "HEAD", ref],
            ok_codes=(0, 1),
        ).stdout
        tree, conflicts = parse_merge_tree(output)
        base = ["diff", "--no-color", "--no-ext-diff", "--no-renames", "-z"]
        names = self._runner.run([*base, "--name-status", "HEAD", tree, "--"]).stdout
        numbers = self._runner.run([*base, "--numstat", "HEAD", tree, "--"]).stdout
        files = merge_file_stats(parse_name_status(names), parse_numstat(numbers))
        known = {f.path for f in files}
        extra = [FileStat(path, "M", None, 0, 0, False) for path in sorted(conflicts - known)]
        return MergePreview(source, target, False, tree, tuple(files + extra), conflicts)

    def merge_file_diff(self, tree: str, path: str) -> DiffResult:
        """Diff of one file between HEAD and the simulated merge result."""
        if _TREE_RE.fullmatch(tree) is None:
            raise GitCommandError("Árvore inválida")
        _check_paths([path])
        args = ["diff", "--no-color", "--no-ext-diff", "--no-renames", "HEAD", tree, "--", path]
        return build_diff_result(self._runner.run(args).stdout)

    def merge_all(self, source: str) -> Outcome:
        """Real merge (`--no-ff`); conflicts leave the merge in progress."""
        ref = _ref(source)
        self._require_ready()
        self._runner.run(["rev-parse", "--verify", "--quiet", ref])
        result = self._runner.run(
            ["merge", "--no-ff", "--no-edit", source], timeout=REMOTE_TIMEOUT, ok_codes=(0, 1)
        )
        if result.returncode == 0:
            return Outcome(OutcomeKind.DONE, f"Merge de {source} concluído")
        if self.in_progress() is Operation.MERGE:
            return Outcome(OutcomeKind.CONFLICTS, "Merge com conflitos: resolva na aba Alterações")
        raise GitCommandError(result.stderr.strip() or "Falha no merge", 1)

    def merge_partial(self, source: str, paths: list[str], message: str) -> Outcome:
        """Regular commit with only `paths`, in the state they would have after the merge.

        The source branch is not recorded as merged.
        """
        if not paths:
            raise IntegrationError(MSG_NO_FILES)
        if not message.strip():
            raise GitCommandError("A mensagem de commit é obrigatória")
        _check_paths(paths)
        self._require_ready()
        preview = self.merge_preview(source)
        if preview.tree is None:
            raise IntegrationError(f"A branch {source} já está mesclada")
        known = {f.path for f in preview.files}
        for path in paths:
            if path in preview.conflicts:
                raise IntegrationError(MSG_CONFLICT_SELECTED.format(path=path))
            if path not in known:
                raise IntegrationError(MSG_UNKNOWN_FILE.format(path=path))
        self._runner.run(
            ["restore", f"--source={preview.tree}", "--staged", "--worktree", "--", *paths]
        )
        self._runner.run(["commit", "-m", message, "--", *paths], timeout=REMOTE_TIMEOUT)
        short = self._runner.run(["rev-parse", "--short", "HEAD"]).stdout.strip()
        return Outcome(OutcomeKind.DONE, f"Commit {short}: {len(paths)} arquivo(s) de {source}")

    def continue_operation(self) -> Outcome:
        operation = self.in_progress()
        if operation is None:
            raise IntegrationError("Nenhuma operação em andamento")
        conflicts = self._status().conflicts
        if conflicts:
            raise IntegrationError(MSG_UNRESOLVED.format(n=len(conflicts)))
        command = operation.value
        result = self._runner.run([command, "--continue"], timeout=REMOTE_TIMEOUT, ok_codes=(0, 1))
        if result.returncode == 0:
            if self.in_progress() is not None:
                if operation is Operation.REBASE and not self._status().conflicts:
                    return Outcome(OutcomeKind.PAUSED, MSG_REBASE_PAUSED)
                return Outcome(OutcomeKind.CONFLICTS, "Próximo commit parou em um conflito")
            self.remove_rebase_scratch()
            return Outcome(OutcomeKind.DONE, f"{operation.label} concluído")
        if self.in_progress() is not None and self._status().conflicts:
            return Outcome(OutcomeKind.CONFLICTS, "Próximo commit parou em um conflito")
        raise GitCommandError(result.stderr.strip() or result.stdout.strip() or "Falha", 1)

    def abort_operation(self) -> Outcome:
        operation = self.in_progress()
        if operation is None:
            raise IntegrationError("Nenhuma operação em andamento")
        command = operation.value
        self._runner.run([command, "--abort"])
        self.remove_rebase_scratch()
        return Outcome(OutcomeKind.DONE, f"{operation.label} abortado")
