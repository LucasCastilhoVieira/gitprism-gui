"""History tools: undo last commit, blame, compare refs, file at a commit and reflog.

No UI dependency. Never uses `--force`, `--amend` or `--hard`; user-supplied
refs are resolved to full hashes before they reach a diff/restore command.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from gitprism.git.errors import GitCommandError, GitPrismError
from gitprism.git.integration import IntegrationService
from gitprism.git.models import DiffResult, FileStat
from gitprism.git.runner import GitRunner
from gitprism.git.service import (
    SEARCH_TIMEOUT,
    build_diff_result,
    is_valid_commit_hash,
    merge_file_stats,
    parse_name_status,
    parse_numstat,
)

REFLOG_LIMIT = 200
MAX_BLAME_LINES = 20000
MAX_FILE_CHARS = 1_000_000
UNCOMMITTED_HASH = "0" * 40
_FIELD_SEP = "\x1f"

MSG_NO_COMMITS = "O repositório ainda não tem commits."
MSG_UNDO_IN_PROGRESS = (
    "Há uma operação em andamento (merge, cherry-pick ou revert): termine ou aborte antes."
)
MSG_UNDO_ROOT = "Este é o primeiro commit: não há commit anterior para voltar."
MSG_UNDO_MERGE = "O último commit é um merge: desfazê-lo aqui não é suportado."
MSG_UNDO_PUBLISHED = (
    "O último commit já foi enviado ao remote. Desfazê-lo exigiria push com --force, "
    "que o gitprism não usa. Use “Reverter commit” no histórico."
)
MSG_UNDO_CHANGED = "O último commit mudou desde a confirmação. Tente de novo."
MSG_NOT_IN_BRANCH = "Este commit não faz parte da branch atual."
MSG_RANGE_PUBLISHED = (
    "Este commit já foi enviado ao remote. Desfazê-lo exigiria push com --force, que o "
    "gitprism não usa. Use “Reverter commit”."
)
MSG_RANGE_MERGE = (
    "Há um commit de merge entre este e o mais recente: desfazer aqui não é suportado."
)
MSG_RANGE_CHANGED = "A branch mudou desde a confirmação. Tente de novo."
MSG_BAD_REF = "Referência inválida: {ref}"
MSG_BAD_PATH = "Caminho de arquivo inválido"
MSG_BINARY = "Arquivo binário: sem prévia de texto."
MSG_NOT_COMMIT = "Hash de commit inválido"
MSG_RESET_IN_PROGRESS = MSG_UNDO_IN_PROGRESS


@dataclass(frozen=True)
class UndoRange:
    """Commits that `undo_through` would take out of the branch (newest first)."""

    target: str  # commit the branch goes back to
    head: str
    commits: tuple[UndoTarget, ...]


class HistoryToolError(GitPrismError):
    """A history tool precondition is not met."""


@dataclass(frozen=True)
class UndoTarget:
    """Commit that `undo_last_commit` would remove from the branch."""

    full_hash: str
    subject: str
    message: str = ""

    @property
    def short_hash(self) -> str:
        return self.full_hash[:7]


@dataclass(frozen=True)
class BlameLine:
    number: int
    full_hash: str
    author: str
    date: str
    summary: str
    content: str

    @property
    def short_hash(self) -> str:
        return self.full_hash[:7]

    @property
    def committed(self) -> bool:
        return self.full_hash != UNCOMMITTED_HASH


@dataclass(frozen=True)
class CompareResult:
    left: str  # full hash
    right: str  # full hash
    only_left: int
    only_right: int
    files: tuple[FileStat, ...]


@dataclass(frozen=True)
class Divergence:
    """How two refs split: commits only on each side and their common ancestor."""

    left: str  # full hash
    right: str  # full hash
    only_left: frozenset[str]
    only_right: frozenset[str]
    left_count: int  # real totals (the sets stop at MAX_DIVERGENCE)
    right_count: int
    base: str | None  # merge base; None when the histories are unrelated


MAX_DIVERGENCE = 5000


@dataclass(frozen=True)
class FileContent:
    text: str
    binary: bool = False
    truncated: bool = False


@dataclass(frozen=True)
class ReflogEntry:
    index: int
    full_hash: str
    selector: str
    action: str
    relative_date: str
    subject: str

    @property
    def short_hash(self) -> str:
        return self.full_hash[:7]


@dataclass(frozen=True)
class RefChoice:
    """A ref offered in the compare dialog."""

    name: str
    kind: str  # "branch", "remote" or "tag"


def _check_path(path: str) -> None:
    if not path or "\0" in path or path.startswith("-"):
        raise GitCommandError(MSG_BAD_PATH)


def parse_blame(output: str) -> list[BlameLine]:
    """Parse `git blame --line-porcelain`."""
    lines: list[BlameLine] = []
    current: dict[str, str] = {}
    full_hash = ""
    number = 0
    for raw in output.split("\n"):
        if raw.startswith("\t"):
            if full_hash:
                lines.append(
                    BlameLine(
                        number,
                        full_hash,
                        current.get("author", ""),
                        _blame_date(current.get("author-time", "")),
                        current.get("summary", ""),
                        raw[1:],
                    )
                )
            full_hash = ""
            current = {}
            continue
        head = raw.split(" ")
        if not full_hash and len(head) >= 3 and len(head[0]) in (40, 64) and head[2].isdigit():
            full_hash, number = head[0], int(head[2])
            continue
        key, _, value = raw.partition(" ")
        if key:
            current[key] = value
    return lines


def _blame_date(timestamp: str) -> str:
    try:
        return datetime.fromtimestamp(int(timestamp), timezone.utc).strftime("%Y-%m-%d")
    except (ValueError, OverflowError, OSError):
        return ""


def parse_reflog(output: str) -> list[ReflogEntry]:
    entries: list[ReflogEntry] = []
    for record in output.split("\0"):
        record = record.strip("\n")
        if not record:
            continue
        fields = record.split(_FIELD_SEP, 4)
        if len(fields) != 5 or not is_valid_commit_hash(fields[0]):
            continue
        full_hash, selector, action, relative, subject = fields
        entries.append(ReflogEntry(len(entries), full_hash, selector, action, relative, subject))
    return entries


class HistoryTools:
    """Operations on the history that are not part of the basic service."""

    def __init__(self, runner: GitRunner) -> None:
        self._runner = runner
        self._integration = IntegrationService(runner)

    def _has_commits(self) -> bool:
        result = self._runner.run(["rev-parse", "--verify", "--quiet", "HEAD"], ok_codes=(0, 1))
        return result.returncode == 0

    def resolve_ref(self, ref: str) -> str:
        """Full commit hash of a branch, tag or hash typed by the user."""
        text = ref.strip()
        if (
            not text
            or text.startswith("-")
            or any(ch.isspace() or not ch.isprintable() for ch in text)
        ):
            raise HistoryToolError(MSG_BAD_REF.format(ref=ref.strip()[:80]))
        result = self._runner.run(
            ["rev-parse", "--verify", "--quiet", f"{text}^{{commit}}"], ok_codes=(0, 1)
        )
        value = result.stdout.strip()
        if result.returncode != 0 or not is_valid_commit_hash(value):
            raise HistoryToolError(MSG_BAD_REF.format(ref=text[:80]))
        return value

    def list_refs(self) -> list[RefChoice]:
        """Local branches, remote branches and tags, in that order."""
        output = self._runner.run(
            [
                "for-each-ref",
                "--sort=refname",
                "--format=%(refname)",
                "refs/heads",
                "refs/remotes",
                "refs/tags",
            ]
        ).stdout
        choices: list[RefChoice] = []
        for full in output.splitlines():
            if full.startswith("refs/heads/"):
                choices.append(RefChoice(full[len("refs/heads/") :], "branch"))
            elif full.startswith("refs/remotes/"):
                name = full[len("refs/remotes/") :]
                if not name.endswith("/HEAD"):
                    choices.append(RefChoice(name, "remote"))
            elif full.startswith("refs/tags/"):
                choices.append(RefChoice(full[len("refs/tags/") :], "tag"))
        order = {"branch": 0, "remote": 1, "tag": 2}
        return sorted(choices, key=lambda c: (order[c.kind], c.name))

    def undo_block_reason(self) -> str | None:
        """Why the last commit cannot be undone (None = allowed)."""
        if not self._has_commits():
            return MSG_NO_COMMITS
        if self._integration.in_progress() is not None:
            return MSG_UNDO_IN_PROGRESS
        line = self._runner.run(["rev-list", "--parents", "--max-count=1", "HEAD", "--"]).stdout
        parents = len(line.split()) - 1
        if parents == 0:
            return MSG_UNDO_ROOT
        if parents > 1:
            return MSG_UNDO_MERGE
        remote = self._runner.run(["branch", "--remotes", "--contains", "HEAD"]).stdout
        if remote.strip():
            return MSG_UNDO_PUBLISHED
        return None

    def undo_target(self) -> UndoTarget:
        """The commit that would be undone; raises when it is not allowed."""
        reason = self.undo_block_reason()
        if reason is not None:
            raise HistoryToolError(reason)
        out = self._runner.run(["log", "-1", f"--format=%H{_FIELD_SEP}%B", "HEAD", "--"]).stdout
        full_hash, _, message = out.partition(_FIELD_SEP)
        message = message.strip()
        subject = message.splitlines()[0] if message else ""
        return UndoTarget(full_hash.strip(), subject, message)

    def undo_last_commit(self, expected_hash: str | None = None) -> UndoTarget:
        """`git reset --soft HEAD~1`: the changes stay staged. Returns the undone commit.

        With `expected_hash`, refuses when HEAD is no longer the commit the user confirmed.
        """
        target = self.undo_target()
        if expected_hash is not None and target.full_hash != expected_hash:
            raise HistoryToolError(MSG_UNDO_CHANGED)
        self._runner.run(["reset", "--soft", "HEAD~1"])
        return target

    def undo_range(self, commit_hash: str) -> UndoRange:
        """Check that `commit_hash` and everything after it on the branch can be undone."""
        if not is_valid_commit_hash(commit_hash):
            raise GitCommandError(MSG_NOT_COMMIT)
        if not self._has_commits():
            raise HistoryToolError(MSG_NO_COMMITS)
        if self._integration.in_progress() is not None:
            raise HistoryToolError(MSG_UNDO_IN_PROGRESS)
        inside = self._runner.run(
            ["merge-base", "--is-ancestor", commit_hash, "HEAD"], ok_codes=(0, 1, 128)
        )
        if inside.returncode != 0:
            raise HistoryToolError(MSG_NOT_IN_BRANCH)
        line = self._runner.run(["rev-list", "--parents", "--max-count=1", commit_hash, "--"])
        parents = line.stdout.split()[1:]
        if self._runner.run(["branch", "--remotes", "--contains", commit_hash]).stdout.strip():
            raise HistoryToolError(MSG_RANGE_PUBLISHED)
        if not parents:
            raise HistoryToolError(MSG_UNDO_ROOT)
        target = parents[0]
        span = f"{target}..HEAD"
        merges = self._runner.run(["rev-list", "--merges", "--count", span, "--"]).stdout
        if int(merges.strip() or 0):
            raise HistoryToolError(MSG_RANGE_MERGE)
        head = self.resolve_ref("HEAD")
        out = self._runner.run(["log", "-z", f"--format=%H{_FIELD_SEP}%s", span, "--"]).stdout
        commits = []
        for record in out.split("\0"):
            full, _, subject = record.strip("\n").partition(_FIELD_SEP)
            if is_valid_commit_hash(full):
                commits.append(UndoTarget(full, subject))
        return UndoRange(target, head, tuple(commits))

    def undo_through(self, commit_hash: str, expected_head: str) -> UndoRange:
        """`git reset --soft <parent>`: drop `commit_hash` and newer ones; changes stay staged."""
        plan = self.undo_range(commit_hash)
        if plan.head != expected_head:
            raise HistoryToolError(MSG_RANGE_CHANGED)
        self._runner.run(["reset", "--soft", plan.target])
        return plan

    def blame(self, path: str, commit_hash: str | None = None) -> list[BlameLine]:
        """Who last changed each line of `path` (at `commit_hash`, or the working tree)."""
        _check_path(path)
        args = ["blame", "--line-porcelain", "-M"]
        if commit_hash is not None:
            if not is_valid_commit_hash(commit_hash):
                raise GitCommandError(MSG_NOT_COMMIT)
            args.append(commit_hash)
        result = self._runner.run([*args, "--", path], timeout=SEARCH_TIMEOUT)
        lines = parse_blame(result.stdout)
        return lines[:MAX_BLAME_LINES]

    def compare(self, left: str, right: str) -> CompareResult:
        """Files that differ between two refs (`left` → `right`) and how far apart they are."""
        a, b = self.resolve_ref(left), self.resolve_ref(right)
        base = ["diff", "--no-color", "--no-ext-diff", "-M", "-z"]
        names = self._runner.run([*base, "--name-status", a, b, "--"], timeout=SEARCH_TIMEOUT)
        numbers = self._runner.run([*base, "--numstat", a, b, "--"], timeout=SEARCH_TIMEOUT)
        files = merge_file_stats(parse_name_status(names.stdout), parse_numstat(numbers.stdout))
        counts = self._runner.run(["rev-list", "--left-right", "--count", f"{a}...{b}"]).stdout
        left_count, _, right_count = counts.strip().partition("\t")
        return CompareResult(
            a,
            b,
            int(left_count or 0),
            int(right_count or 0),
            tuple(files),
        )

    def divergence(self, left: str, right: str) -> Divergence:
        """Commits only in `left`, only in `right`, and the merge base (read-only)."""
        a, b = self.resolve_ref(left), self.resolve_ref(right)
        span = f"{a}...{b}"
        out = self._runner.run(
            ["rev-list", "--left-right", f"--max-count={MAX_DIVERGENCE}", span, "--"],
            timeout=SEARCH_TIMEOUT,
        ).stdout.split()
        only_left = frozenset(
            h[1:] for h in out if h.startswith("<") and is_valid_commit_hash(h[1:])
        )
        only_right = frozenset(
            h[1:] for h in out if h.startswith(">") and is_valid_commit_hash(h[1:])
        )
        counts = self._runner.run(["rev-list", "--left-right", "--count", span, "--"]).stdout
        left_count, _, right_count = counts.strip().partition("\t")
        found = self._runner.run(["merge-base", a, b], ok_codes=(0, 1)).stdout.strip()
        base = found if is_valid_commit_hash(found) else None
        return Divergence(
            a, b, only_left, only_right, int(left_count or 0), int(right_count or 0), base
        )

    def compare_diff(self, left_hash: str, right_hash: str, stat: FileStat | None) -> DiffResult:
        """Diff between two resolved hashes: one file, or everything when `stat` is None."""
        if not (is_valid_commit_hash(left_hash) and is_valid_commit_hash(right_hash)):
            raise GitCommandError(MSG_NOT_COMMIT)
        paths: tuple[str, ...] = ()
        if stat is not None:
            for path in stat.paths:
                _check_path(path)
            paths = stat.paths
        args = ["diff", "--no-color", "--no-ext-diff", "-M", left_hash, right_hash, "--", *paths]
        return build_diff_result(self._runner.run(args, timeout=SEARCH_TIMEOUT).stdout)

    def file_at(self, commit_hash: str, path: str) -> FileContent:
        """Content of `path` as it was in `commit_hash`."""
        if not is_valid_commit_hash(commit_hash):
            raise GitCommandError(MSG_NOT_COMMIT)
        _check_path(path)
        text = self._runner.run(["show", f"{commit_hash}:{path}"], timeout=SEARCH_TIMEOUT).stdout
        if "\0" in text:
            return FileContent("", binary=True)
        if len(text) > MAX_FILE_CHARS:
            return FileContent(text[:MAX_FILE_CHARS], truncated=True)
        return FileContent(text)

    def restore_file(self, commit_hash: str, path: str) -> None:
        """Overwrite the working-tree file with its version at `commit_hash` (not staged)."""
        if not is_valid_commit_hash(commit_hash):
            raise GitCommandError(MSG_NOT_COMMIT)
        _check_path(path)
        self._runner.run(["cat-file", "-e", f"{commit_hash}:{path}"])
        self._runner.run(["restore", f"--source={commit_hash}", "--worktree", "--", path])

    def reflog(self, limit: int = REFLOG_LIMIT) -> list[ReflogEntry]:
        """Where HEAD has been, newest first."""
        if not self._has_commits():
            return []
        fmt = _FIELD_SEP.join(["%H", "%gd", "%gs", "%ar", "%s"])
        output = self._runner.run(
            ["log", "-g", "-z", f"--max-count={limit}", f"--format={fmt}", "HEAD", "--"]
        ).stdout
        return parse_reflog(output)

    def reset_to(self, commit_hash: str) -> None:
        """`git reset --keep`: move the current branch to a commit, keeping local changes.

        Git refuses when a local change would be overwritten, so nothing is lost.
        """
        if not is_valid_commit_hash(commit_hash):
            raise GitCommandError(MSG_NOT_COMMIT)
        if self._integration.in_progress() is not None:
            raise HistoryToolError(MSG_RESET_IN_PROGRESS)
        self._runner.run(["cat-file", "-e", f"{commit_hash}^{{commit}}"])
        self._runner.run(["reset", "--keep", commit_hash])
