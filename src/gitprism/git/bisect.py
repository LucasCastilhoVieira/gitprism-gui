"""Guided `git bisect`: find the commit that introduced a bug. No UI dependency.

The user marks the commit git checked out as good, bad or skipped; gitprism
never runs commands for them (no `bisect run`). A bisect needs a clean tree,
because every step checks out another commit. `reset` returns to the branch the
bisect started from.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from gitprism.git.errors import GitPrismError
from gitprism.git.integration import IntegrationService
from gitprism.git.runner import REMOTE_TIMEOUT, GitRunner
from gitprism.git.service import parse_status

_FIELD_SEP = "\x1f"
_LOG_RE = re.compile(r"^# (bad|good|skip|first bad commit): \[([0-9a-f]{4,64})\] ?(.*)$")
_VARS_RE = re.compile(r"^(bisect_nr|bisect_steps)=(-?\d+)$", re.M)

MSG_NO_COMMITS = "O repositório ainda não tem commits."
MSG_IN_PROGRESS = (
    "Há uma operação em andamento (merge, cherry-pick, revert ou rebase): termine ou aborte antes."
)
MSG_ACTIVE = "Já há uma busca (bisect) em andamento."
MSG_NOT_ACTIVE = "Nenhuma busca (bisect) em andamento."
MSG_FINISHED = "A busca já terminou: veja o commit encontrado ou encerre a busca."
MSG_DIRTY = (
    "Há alterações não commitadas (staged ou não staged). "
    "A busca troca de commit a cada passo: faça commit, descarte ou guarde (stash) antes."
)
MSG_BAD_REF = "Referência inválida: {ref}"
MSG_SAME = "O commit ruim e o commit bom precisam ser diferentes."
MSG_NOT_ANCESTOR = (
    "O commit bom precisa ser mais antigo que o ruim (ancestral dele). "
    "Troque os campos se estiverem invertidos."
)


class BisectError(GitPrismError):
    """The bisect cannot start or the step is not allowed."""


class Verdict(Enum):
    GOOD = "good"
    BAD = "bad"
    SKIP = "skip"

    @property
    def label(self) -> str:
        return {"good": "bom", "bad": "ruim", "skip": "pulado"}[self.value]


@dataclass(frozen=True)
class BisectMark:
    verdict: Verdict
    full_hash: str
    subject: str

    @property
    def short_hash(self) -> str:
        return self.full_hash[:7]


@dataclass(frozen=True)
class BisectCommit:
    full_hash: str
    subject: str

    @property
    def short_hash(self) -> str:
        return self.full_hash[:7]


@dataclass(frozen=True)
class BisectState:
    active: bool
    original: str | None = None  # branch (or commit) the bisect started from
    marks: tuple[BisectMark, ...] = ()
    current: BisectCommit | None = None  # the commit that is checked out now
    first_bad: BisectCommit | None = None  # set when the search is over
    remaining: int | None = None  # revisions left to test after the current one
    steps: int | None = None  # rough number of steps left

    @property
    def finished(self) -> bool:
        return self.first_bad is not None


def parse_bisect_log(output: str) -> tuple[tuple[BisectMark, ...], BisectCommit | None]:
    """Marks (in order) and the first bad commit from `git bisect log`."""
    marks: list[BisectMark] = []
    first_bad: BisectCommit | None = None
    for line in output.splitlines():
        match = _LOG_RE.match(line)
        if match is None:
            continue
        kind, full_hash, subject = match.groups()
        if kind == "first bad commit":
            first_bad = BisectCommit(full_hash, subject)
        else:
            marks.append(BisectMark(Verdict(kind), full_hash, subject))
    return tuple(marks), first_bad


def parse_bisect_vars(output: str) -> tuple[int | None, int | None]:
    """(revisions left, steps) from `rev-list --bisect-vars`; None when git reports -1."""
    found = {key: int(value) for key, value in _VARS_RE.findall(output)}
    nr, steps = found.get("bisect_nr"), found.get("bisect_steps")
    if nr is None or nr < 0:
        return None, None
    return nr, steps


class BisectService:
    def __init__(self, runner: GitRunner) -> None:
        self._runner = runner
        self._integration = IntegrationService(runner)

    def _git_path(self, name: str) -> str:
        return self._runner.run(["rev-parse", "--git-path", name]).stdout.strip()

    def is_active(self) -> bool:
        path = self._runner.cwd / self._git_path("BISECT_LOG")
        return path.exists()

    def _clean_tree(self) -> bool:
        status = self._runner.run(
            ["status", "--porcelain=v1", "-z", "--branch", "--untracked-files=no"]
        ).stdout
        snapshot = parse_status(status)
        return not (snapshot.staged or snapshot.unstaged or snapshot.conflicts)

    def block_reason(self) -> str | None:
        """Why a new bisect cannot start (None = allowed)."""
        head = self._runner.run(["rev-parse", "--verify", "--quiet", "HEAD"], ok_codes=(0, 1))
        if head.returncode != 0:
            return MSG_NO_COMMITS
        if self.is_active():
            return MSG_ACTIVE
        if self._integration.in_progress() is not None:
            return MSG_IN_PROGRESS
        if not self._clean_tree():
            return MSG_DIRTY
        return None

    def state(self) -> BisectState:
        if not self.is_active():
            return BisectState(active=False)
        log = self._runner.run(["bisect", "log"], ok_codes=(0, 1)).stdout
        marks, first_bad = parse_bisect_log(log)
        start = self._runner.cwd / self._git_path("BISECT_START")
        original = start.read_text(encoding="utf-8").strip() if start.exists() else None
        current = self._head_commit()
        remaining = steps = None
        bad = [m.full_hash for m in marks if m.verdict is Verdict.BAD]
        good = [m.full_hash for m in marks if m.verdict is Verdict.GOOD]
        if first_bad is None and bad and good:
            out = self._runner.run(
                ["rev-list", "--bisect-vars", bad[-1], "--not", *good, "--"], ok_codes=(0, 1)
            ).stdout
            remaining, steps = parse_bisect_vars(out)
        return BisectState(True, original or None, marks, current, first_bad, remaining, steps)

    def _head_commit(self) -> BisectCommit | None:
        out = self._runner.run(
            ["log", "-1", f"--format=%H{_FIELD_SEP}%s", "HEAD", "--"], ok_codes=(0, 128)
        ).stdout
        full_hash, _, subject = out.strip().partition(_FIELD_SEP)
        return BisectCommit(full_hash, subject) if full_hash else None

    def resolve(self, ref: str) -> str:
        """Full hash of `ref`; raises `BisectError` when it is not a commit."""
        text = ref.strip()
        if not text or text.startswith("-") or any(c in text for c in "\0\n\r"):
            raise BisectError(MSG_BAD_REF.format(ref=ref.strip() or "(vazio)"))
        result = self._runner.run(
            ["rev-parse", "--verify", "--quiet", f"{text}^{{commit}}"], ok_codes=(0, 1)
        )
        if result.returncode != 0:
            raise BisectError(MSG_BAD_REF.format(ref=text))
        return result.stdout.strip()

    def start(self, bad: str, good: str) -> BisectState:
        """Begin a bisect between a bad commit and an older good one."""
        reason = self.block_reason()
        if reason is not None:
            raise BisectError(reason)
        bad_hash, good_hash = self.resolve(bad), self.resolve(good)
        if bad_hash == good_hash:
            raise BisectError(MSG_SAME)
        ancestor = self._runner.run(
            ["merge-base", "--is-ancestor", good_hash, bad_hash], ok_codes=(0, 1)
        )
        if ancestor.returncode != 0:
            raise BisectError(MSG_NOT_ANCESTOR)
        self._runner.run(["bisect", "start", bad_hash, good_hash, "--"], timeout=REMOTE_TIMEOUT)
        return self.state()

    def mark(self, verdict: Verdict) -> BisectState:
        """Mark the commit that is checked out now and move to the next one."""
        current = self.state()
        if not current.active:
            raise BisectError(MSG_NOT_ACTIVE)
        if current.finished:
            raise BisectError(MSG_FINISHED)
        self._runner.run(["bisect", verdict.value], timeout=REMOTE_TIMEOUT)
        return self.state()

    def reset(self) -> BisectState:
        """End the bisect and go back to where it started."""
        if not self.is_active():
            raise BisectError(MSG_NOT_ACTIVE)
        self._runner.run(["bisect", "reset"], timeout=REMOTE_TIMEOUT)
        return self.state()
