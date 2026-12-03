"""Git service: high-level operations and parsing. No UI dependency."""

from __future__ import annotations

import re
from pathlib import Path

from gitprism.git.errors import (
    AmbiguousHashError,
    BareRepositoryError,
    BranchExistsError,
    DetachedHeadError,
    DiscardNotAllowedError,
    GitCommandError,
    InvalidBranchNameError,
    InvalidSearchError,
    NoRemoteError,
    NotARepositoryError,
    NoUpstreamError,
)
from gitprism.git.models import (
    Branch,
    Commit,
    DiffResult,
    FileChange,
    FileStat,
    Group,
    LocalCommits,
    LogFilter,
    LogFilterKind,
    StatusSnapshot,
)
from gitprism.git.runner import LOCAL_TIMEOUT, REMOTE_TIMEOUT, GitRunner

LOG_PAGE_SIZE = 200
MAX_LOCAL_COMMITS = 5000
SEARCH_TIMEOUT = 30.0
MAX_SEARCH_CHARS = 200
MAX_HASH_CANDIDATES = 20
MSG_INVALID_HASH = "Hash inválido (4 a 64 caracteres hexadecimais)"
MSG_AMBIGUOUS_HASH = "Hash ambíguo: digite mais caracteres"
MSG_DISCARD_UNTRACKED = "Arquivo não rastreado: não há alterações a descartar com o git"
MSG_DISCARD_CONFLICT = "Arquivo em conflito: resolva o conflito fora do gitprism"
MSG_DISCARD_NO_COMMITS = "Repositório sem commits: não há versão anterior para restaurar"
MAX_DIFF_LINES = 5000
DEFAULT_REMOTE = "origin"

_CONFLICT_CODES = frozenset({"DD", "AU", "UD", "UA", "DU", "AA", "UU"})
_BRANCH_RE = re.compile(r"^(?P<branch>\S+?)(?:\.\.\.(?P<upstream>\S+))?(?: \[(?P<track>.*)\])?$")
_AHEAD_RE = re.compile(r"ahead (\d+)")
_BEHIND_RE = re.compile(r"behind (\d+)")
_FIELD_SEP = "\x1f"
_COMMIT_HASH_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_HASH_PREFIX_RE = re.compile(r"[0-9a-f]{4,64}")
_SHOW_ARGS = [
    "show",
    "--no-color",
    "--no-ext-diff",
    "--format=",
    "-m",
    "--first-parent",
    "-M",
]
# Fields: hash, author, e-mail, relative date, date, parents, full ref names, subject, body.
_LOG_FORMAT = _FIELD_SEP.join(["%H", "%an", "%ae", "%ar", "%ai", "%P", "%D", "%s", "%B"])
_STATUS_MAP = {"A": "A", "M": "M", "D": "D", "R": "R", "T": "T", "C": "A"}


def validate_branch_name_syntax(name: str) -> None:
    """Local branch name checks (before calling git)."""
    if not name:
        raise InvalidBranchNameError("O nome da branch é obrigatório")
    if name.startswith("-"):
        raise InvalidBranchNameError("O nome da branch não pode começar com '-'")
    if any(ch.isspace() for ch in name):
        raise InvalidBranchNameError("O nome da branch não pode conter espaços")


def is_valid_commit_hash(value: str) -> bool:
    """Whether `value` is a full lowercase hash (SHA-1 or SHA-256)."""
    return _COMMIT_HASH_RE.fullmatch(value) is not None


def normalize_search_text(text: str) -> tuple[str, bool]:
    """Strip control chars/NUL, trim and cap at `MAX_SEARCH_CHARS`; tells whether it was cut."""
    cleaned = "".join(ch for ch in text if ch.isprintable()).strip()
    if len(cleaned) > MAX_SEARCH_CHARS:
        return cleaned[:MAX_SEARCH_CHARS].strip(), True
    return cleaned, False


def validate_hash_prefix(text: str) -> str:
    """Hash prefix (4 to 64 hex) normalized to lowercase, or `InvalidSearchError`."""
    prefix = text.strip().lower()
    if _HASH_PREFIX_RE.fullmatch(prefix) is None:
        raise InvalidSearchError(MSG_INVALID_HASH)
    return prefix


def discard_block_reason(change: FileChange, *, has_commits: bool) -> str | None:
    """Why `change` cannot be discarded (None = allowed)."""
    if change.group is Group.UNTRACKED:
        return MSG_DISCARD_UNTRACKED
    if change.group is Group.CONFLICT:
        return MSG_DISCARD_CONFLICT
    if change.group is Group.STAGED and not has_commits:
        return MSG_DISCARD_NO_COMMITS
    return None


def parse_name_status(output: str) -> list[tuple[str, str, str | None]]:
    """Parse `--name-status -z`: list of (status, path, source)."""
    parts = output.split("\0")
    result: list[tuple[str, str, str | None]] = []
    index = 0
    while index < len(parts):
        code = parts[index]
        index += 1
        if not code:
            continue
        status = _STATUS_MAP.get(code[0], "M")
        if code[0] in "RC":
            if index + 1 >= len(parts):
                break
            orig, path = parts[index], parts[index + 1]
            index += 2
            result.append((status, path, orig if code[0] == "R" else None))
        else:
            if index >= len(parts):
                break
            result.append((status, parts[index], None))
            index += 1
    return result


def parse_numstat(output: str) -> list[tuple[str, int, int, bool]]:
    """Parse `--numstat -z`: list of (destination path, +, -, binary)."""
    parts = output.split("\0")
    result: list[tuple[str, int, int, bool]] = []
    index = 0
    while index < len(parts):
        token = parts[index]
        index += 1
        if not token:
            continue
        fields = token.split("\t", 2)
        if len(fields) != 3:
            continue
        added, removed, path = fields
        if path == "" and index + 1 < len(parts):
            path = parts[index + 1]
            index += 2
        binary = added == "-" or removed == "-"
        result.append((path, 0 if binary else int(added), 0 if binary else int(removed), binary))
    return result


def merge_file_stats(
    names: list[tuple[str, str, str | None]], numbers: list[tuple[str, int, int, bool]]
) -> list[FileStat]:
    """Join statuses and counts (same order as git; falls back to lookup by path)."""
    by_path = {path: (added, removed, binary) for path, added, removed, binary in numbers}
    stats: list[FileStat] = []
    for position, (status, path, orig) in enumerate(names):
        if len(numbers) == len(names) and numbers[position][0] == path:
            _p, added, removed, binary = numbers[position]
        else:
            added, removed, binary = by_path.get(path, (0, 0, False))
        stats.append(FileStat(path, status, orig, added, removed, binary))
    return stats


def parse_status(output: str, head_short: str | None = None) -> StatusSnapshot:
    """Parse the output of `git status --porcelain=v1 -z --branch`."""
    parts = output.split("\0")
    branch: str | None = None
    detached = False
    unborn = False
    upstream: str | None = None
    ahead = behind = 0
    changes: list[FileChange] = []

    index = 0
    while index < len(parts):
        entry = parts[index]
        index += 1
        if not entry:
            continue
        if entry.startswith("## "):
            text = entry[3:]
            if text.startswith("No commits yet on "):
                unborn = True
                branch = text[len("No commits yet on ") :]
            elif text.startswith("Initial commit on "):
                unborn = True
                branch = text[len("Initial commit on ") :]
            elif text.startswith("HEAD (no branch)"):
                detached = True
            else:
                match = _BRANCH_RE.match(text)
                if match is not None:
                    branch = match.group("branch")
                    upstream = match.group("upstream")
                    track = match.group("track") or ""
                    found_ahead = _AHEAD_RE.search(track)
                    found_behind = _BEHIND_RE.search(track)
                    ahead = int(found_ahead.group(1)) if found_ahead else 0
                    behind = int(found_behind.group(1)) if found_behind else 0
            continue
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:]
        orig: str | None = None
        if ("R" in code or "C" in code) and index < len(parts):
            orig = parts[index]
            index += 1
        changes.extend(_classify(code, path, orig))

    return StatusSnapshot(
        branch=branch,
        detached=detached,
        head_short=head_short if detached else None,
        upstream=upstream,
        ahead=ahead,
        behind=behind,
        has_commits=not unborn,
        changes=tuple(changes),
    )


def _classify(code: str, path: str, orig: str | None) -> list[FileChange]:
    if code == "??":
        return [FileChange(path, "?", Group.UNTRACKED)]
    if code in _CONFLICT_CODES:
        return [FileChange(path, code, Group.CONFLICT)]
    result: list[FileChange] = []
    if code[0] != " ":
        result.append(FileChange(path, code[0], Group.STAGED, orig))
    if code[1] != " ":
        result.append(FileChange(path, code[1], Group.UNSTAGED))
    return result


def parse_refs(decoration: str) -> tuple[str, ...]:
    """Full ref names of `%D` with `--decorate=full` (`HEAD` first when it points here)."""
    refs: list[str] = []
    for part in decoration.split(", "):
        part = part.strip()
        if not part:
            continue
        if part.startswith("HEAD -> "):
            refs.extend(("HEAD", part[len("HEAD -> ") :]))
        elif part.startswith("tag: "):
            refs.append(part[len("tag: ") :])
        else:
            refs.append(part)
    return tuple(r for r in refs if r != "refs/stash")


def parse_log(output: str) -> list[Commit]:
    """Parse `git log -z` with fields separated by 0x1f."""
    commits: list[Commit] = []
    for record in output.split("\0"):
        record = record.lstrip("\n")
        if not record:
            continue
        fields = record.split(_FIELD_SEP, 8)
        if len(fields) != 9:
            continue
        full_hash, author, email, relative, absolute, parents, refs, subject, message = fields
        commits.append(
            Commit(
                full_hash,
                author,
                relative,
                absolute,
                subject,
                message.strip(),
                author_email=email,
                parents=tuple(parents.split()),
                refs=parse_refs(refs),
            )
        )
    return commits


def build_diff_result(text: str) -> DiffResult:
    """Detect binary content and truncate very large diffs."""
    lines = text.splitlines()
    for line in lines:
        if line.startswith("Binary files ") or line == "GIT binary patch":
            return DiffResult("", binary=True)
    if len(lines) > MAX_DIFF_LINES:
        omitted = len(lines) - MAX_DIFF_LINES
        return DiffResult("\n".join(lines[:MAX_DIFF_LINES]) + "\n", omitted_lines=omitted)
    return DiffResult(text)


class GitService:
    """Git operations on an already resolved repository."""

    def __init__(self, runner: GitRunner) -> None:
        self._runner = runner

    @property
    def root(self) -> Path:
        return self._runner.cwd

    @property
    def runner(self) -> GitRunner:
        """Runner used by companion services (e.g. cherry-pick and merge)."""
        return self._runner

    def watch_paths(self, limit: int) -> tuple[Path, list[Path]]:
        """Git dir and the worktree folders that hold tracked or untracked files.

        Ignored folders (`.venv`, `node_modules`...) are left out. Above `limit`
        folders only the root is returned.
        """
        git_dir = Path(self._runner.run(["rev-parse", "--absolute-git-dir"]).stdout.strip())
        listed = self._runner.run(
            ["ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            timeout=SEARCH_TIMEOUT,
        ).stdout
        root = self.root
        folders: set[str] = {""}
        for path in listed.split("\0"):
            parent = path.rpartition("/")[0]
            while parent and parent not in folders:
                folders.add(parent)
                parent = parent.rpartition("/")[0]
            if len(folders) > limit:
                return git_dir, [root]
        return git_dir, sorted(root / folder for folder in folders)

    def status(self) -> StatusSnapshot:
        output = self._runner.run(
            ["status", "--porcelain=v1", "-z", "--branch", "--untracked-files=all"]
        ).stdout
        snapshot = parse_status(output)
        if snapshot.detached:
            short = self._runner.run(["rev-parse", "--short", "HEAD"]).stdout.strip()
            return parse_status(output, head_short=short)
        return snapshot

    def stage(self, change: FileChange) -> None:
        self._runner.run(["add", "--", *change.paths])

    def stage_all(self) -> None:
        self._runner.run(["add", "-A"])

    def unstage(self, change: FileChange, *, has_commits: bool) -> None:
        if has_commits:
            self._runner.run(["restore", "--staged", "--", *change.paths])
        else:
            self._runner.run(["rm", "--cached", "-r", "--quiet", "--", *change.paths])

    def unstage_all(self, *, has_commits: bool) -> None:
        if has_commits:
            self._runner.run(["restore", "--staged", "--", "."])
        else:
            self._runner.run(["rm", "--cached", "-r", "--quiet", "--", "."])

    def discard(self, change: FileChange, *, has_commits: bool) -> None:
        """Discard the changes of a file (irreversible).

        Unstaged: restore the working tree from the index. Staged: restore index
        and working tree from HEAD. Untracked files and conflicts are rejected.
        """
        reason = discard_block_reason(change, has_commits=has_commits)
        if reason is not None:
            raise DiscardNotAllowedError(reason)
        if change.group is Group.STAGED:
            args = ["restore", "--staged", "--worktree", "--source=HEAD", "--", *change.paths]
        else:
            args = ["restore", "--worktree", "--", *change.paths]
        self._runner.run(args)

    def commit(self, message: str) -> str:
        """Create a commit with the staged files and return the short hash."""
        if not message.strip():
            raise GitCommandError("A mensagem de commit é obrigatória")
        self._runner.run(["commit", "-m", message], timeout=REMOTE_TIMEOUT)
        return self._runner.run(["rev-parse", "--short", "HEAD"]).stdout.strip()

    def recent_messages(self, limit: int = 10) -> list[str]:
        """Full messages of the latest commits (newest first, repeated ones dropped)."""
        result = self._runner.run(
            ["log", "-z", "--format=%B", f"--max-count={limit * 2}", "HEAD", "--"],
            ok_codes=(0, 128),
        )
        seen: set[str] = set()
        messages: list[str] = []
        for record in result.stdout.split("\0"):
            message = record.strip()
            if message and message not in seen:
                seen.add(message)
                messages.append(message)
        return messages[:limit]

    def branches(self) -> list[Branch]:
        output = self._runner.run(
            ["for-each-ref", "--sort=refname", "--format=%(HEAD)%09%(refname:short)", "refs/heads"]
        ).stdout
        result: list[Branch] = []
        for line in output.splitlines():
            marker, _, name = line.partition("\t")
            if name:
                result.append(Branch(name, marker.strip() == "*"))
        return sorted(result, key=lambda b: b.name)

    def validate_branch_name(self, name: str) -> None:
        validate_branch_name_syntax(name)
        result = self._runner.run(["check-ref-format", "--branch", name], ok_codes=(0, 1, 128))
        if result.returncode != 0:
            raise InvalidBranchNameError(f"Nome de branch inválido: {name}")

    def branch_exists(self, name: str) -> bool:
        result = self._runner.run(
            ["rev-parse", "--verify", "--quiet", f"refs/heads/{name}"], ok_codes=(0, 1)
        )
        return result.returncode == 0

    def switch_branch(self, name: str) -> None:
        validate_branch_name_syntax(name)
        self._runner.run(["switch", name])

    def create_branch(self, name: str) -> None:
        self.validate_branch_name(name)
        if self.branch_exists(name):
            raise BranchExistsError("Branch já existe")
        self._runner.run(["switch", "-c", name])

    def log(
        self,
        skip: int = 0,
        count: int = LOG_PAGE_SIZE,
        log_filter: LogFilter | None = None,
        *,
        all_branches: bool = False,
        only_local: bool = False,
    ) -> list[Commit]:
        """Commits from HEAD (or every branch/tag), topological order; `log_filter` narrows it.

        `only_local` keeps only commits that are not on any remote branch yet.
        """
        if not self._has_commits():
            return []
        text = ""
        if log_filter is not None:
            text, _cut = normalize_search_text(log_filter.text)
            if not text:
                log_filter = None
        if log_filter is not None and log_filter.kind is LogFilterKind.HASH:
            return self._log_by_hash(text, all_branches) if skip == 0 else []
        args = [
            "log",
            "-z",
            "--topo-order",
            "--decorate=full",
            f"--max-count={count}",
            f"--skip={skip}",
            f"--format={_LOG_FORMAT}",
        ]
        if only_local:
            args += ["--branches", "HEAD"] if all_branches else ["HEAD"]
            args += ["--not", "--remotes"]
        elif all_branches:
            args += ["--branches", "--remotes", "--tags", "HEAD"]
        tail: list[str] = []
        timeout = LOCAL_TIMEOUT
        if log_filter is not None:
            timeout = SEARCH_TIMEOUT
            if log_filter.kind is LogFilterKind.MESSAGE:
                args += ["--fixed-strings", "--regexp-ignore-case", f"--grep={text}"]
            elif log_filter.kind is LogFilterKind.AUTHOR:
                args += ["--fixed-strings", "--regexp-ignore-case", f"--author={text}"]
            else:
                tail = [text]
        # User input goes in a single argument (`--option=value`) or after `--`.
        return parse_log(self._runner.run([*args, "--", *tail], timeout=timeout).stdout)

    def local_commits(self, *, all_branches: bool = False) -> LocalCommits:
        """Hashes of commits that exist only here (not on any remote-tracking branch)."""
        has_remote = bool(self._remotes())
        if not has_remote or not self._has_commits():
            return LocalCommits(has_remote, frozenset())
        revs = ["--branches", "HEAD"] if all_branches else ["HEAD"]
        out = self._runner.run(
            ["rev-list", f"--max-count={MAX_LOCAL_COMMITS + 1}", *revs, "--not", "--remotes", "--"],
            timeout=SEARCH_TIMEOUT,
        ).stdout.split()
        hashes = frozenset(h for h in out[:MAX_LOCAL_COMMITS] if is_valid_commit_hash(h))
        return LocalCommits(True, hashes, len(out) > MAX_LOCAL_COMMITS)

    def _log_by_hash(self, text: str, all_branches: bool = False) -> list[Commit]:
        prefix = validate_hash_prefix(text)
        listed = self._runner.run(["rev-parse", f"--disambiguate={prefix}"], timeout=SEARCH_TIMEOUT)
        candidates = listed.stdout.split()
        if len(candidates) > MAX_HASH_CANDIDATES:
            raise AmbiguousHashError(MSG_AMBIGUOUS_HASH)
        matches = [c for c in candidates if self._is_commit_reachable(c, all_branches)]
        if len(matches) > 1:
            raise AmbiguousHashError(MSG_AMBIGUOUS_HASH)
        if not matches:
            return []
        output = self._runner.run(
            [
                "log",
                "-z",
                "--decorate=full",
                "--max-count=1",
                f"--format={_LOG_FORMAT}",
                matches[0],
                "--",
            ]
        ).stdout
        return parse_log(output)

    def _is_commit_reachable(self, candidate: str, any_ref: bool = False) -> bool:
        if not is_valid_commit_hash(candidate):
            return False
        if any_ref:
            kind = self._runner.run(["cat-file", "-t", candidate], ok_codes=(0, 128))
            return kind.stdout.strip() == "commit"
        result = self._runner.run(
            ["merge-base", "--is-ancestor", candidate, "HEAD"], ok_codes=(0, 1, 128)
        )
        return result.returncode == 0

    def _has_commits(self) -> bool:
        result = self._runner.run(["rev-parse", "--verify", "--quiet", "HEAD"], ok_codes=(0, 1))
        return result.returncode == 0

    def diff(self, change: FileChange) -> DiffResult:
        if change.group is Group.STAGED:
            args = ["diff", "--no-color", "--no-ext-diff", "--cached", "--", *change.paths]
            ok: tuple[int, ...] = (0,)
        elif change.group is Group.UNTRACKED:
            args = [
                "diff",
                "--no-color",
                "--no-ext-diff",
                "--no-index",
                "--",
                "/dev/null",
                change.path,
            ]
            ok = (0, 1)
        else:
            args = ["diff", "--no-color", "--no-ext-diff", "--", *change.paths]
            ok = (0,)
        return build_diff_result(self._runner.run(args, ok_codes=ok).stdout)

    def commit_diff(self, commit_hash: str) -> DiffResult:
        """Diff of a commit (merge: against the first parent; root: everything as additions)."""
        if not is_valid_commit_hash(commit_hash):
            raise GitCommandError("Hash de commit inválido")
        args = [
            "show",
            "--no-color",
            "--no-ext-diff",
            "--format=",
            "-m",
            "--first-parent",
            commit_hash,
            "--",
        ]
        return build_diff_result(self._runner.run(args).stdout)

    def commit_full_diff(self, commit_hash: str) -> DiffResult:
        """Full diff of the commit (all files), truncated at `MAX_DIFF_LINES`.

        Binary content is not detected globally: binary files show up as
        `Binary files ... differ` lines inside their sections.
        """
        self._require_hash(commit_hash)
        text = self._runner.run([*_SHOW_ARGS, commit_hash, "--"]).stdout
        lines = text.splitlines()
        if len(lines) > MAX_DIFF_LINES:
            omitted = len(lines) - MAX_DIFF_LINES
            return DiffResult("\n".join(lines[:MAX_DIFF_LINES]) + "\n", omitted_lines=omitted)
        return DiffResult(text)

    def commit_files(self, commit_hash: str) -> list[FileStat]:
        """Files changed by the commit (merge: against the first parent; root: all A)."""
        self._require_hash(commit_hash)
        names = self._runner.run([*_SHOW_ARGS, "--name-status", "-z", commit_hash, "--"]).stdout
        numbers = self._runner.run([*_SHOW_ARGS, "--numstat", "-z", commit_hash, "--"]).stdout
        return merge_file_stats(parse_name_status(names), parse_numstat(numbers))

    def commit_file_diff(self, commit_hash: str, stat: FileStat) -> DiffResult:
        """Diff of one file of the commit (renames use source and destination)."""
        self._require_hash(commit_hash)
        for path in stat.paths:
            if not path or "\0" in path:
                raise GitCommandError("Caminho de arquivo inválido")
        args = [*_SHOW_ARGS, commit_hash, "--", *stat.paths]
        return build_diff_result(self._runner.run(args).stdout)

    def parent_count(self, commit_hash: str) -> int:
        """Number of parents of the commit (0 = root, 2 or more = merge)."""
        self._require_hash(commit_hash)
        line = self._runner.run(["rev-list", "--parents", "--max-count=1", commit_hash, "--"])
        return max(len(line.stdout.split()) - 1, 0)

    @staticmethod
    def _require_hash(commit_hash: str) -> None:
        if not is_valid_commit_hash(commit_hash):
            raise GitCommandError("Hash de commit inválido")

    def _current_branch(self) -> str:
        name = self._runner.run(["branch", "--show-current"]).stdout.strip()
        if not name:
            raise DetachedHeadError("HEAD desanexado: push/pull indisponíveis")
        return name

    def _has_upstream(self) -> bool:
        result = self._runner.run(
            ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"],
            ok_codes=(0, 128),
        )
        return result.returncode == 0

    def _remotes(self) -> list[str]:
        return self._runner.run(["remote"]).stdout.split()

    def push(self, *, set_upstream: bool = False) -> str:
        """Run push. Without upstream it requires `set_upstream=True` (confirmed by the user)."""
        branch = self._current_branch()
        if not self._remotes():
            raise NoRemoteError("Nenhum remote configurado")
        if self._has_upstream():
            args = ["push"]
        elif set_upstream:
            if DEFAULT_REMOTE not in self._remotes():
                raise NoRemoteError("Nenhum remote configurado")
            args = ["push", "--set-upstream", DEFAULT_REMOTE, branch]
        else:
            raise NoUpstreamError("Branch sem upstream")
        result = self._runner.run(args, timeout=REMOTE_TIMEOUT)
        return (result.stderr or result.stdout).strip()

    def needs_upstream(self) -> bool:
        """Whether push will need to set an upstream (branch without upstream)."""
        self._current_branch()
        return not self._has_upstream()

    def pull(self) -> str:
        """Run `git pull --ff-only`."""
        self._current_branch()
        if not self._remotes():
            raise NoRemoteError("Nenhum remote configurado")
        if not self._has_upstream():
            raise NoUpstreamError("Branch sem upstream")
        result = self._runner.run(["pull", "--ff-only"], timeout=REMOTE_TIMEOUT)
        return (result.stdout or result.stderr).strip()


def open_repository(runner: GitRunner) -> GitService:
    """Resolve the repository root from the runner's cwd."""
    try:
        bare = runner.run(["rev-parse", "--is-bare-repository"]).stdout.strip()
    except GitCommandError as exc:
        raise NotARepositoryError("gitprism: não é um repositório git") from exc
    if bare == "true":
        raise BareRepositoryError("gitprism: repositório bare não suportado")
    try:
        top = runner.run(["rev-parse", "--show-toplevel"]).stdout.strip()
    except GitCommandError as exc:
        raise NotARepositoryError("gitprism: não é um repositório git") from exc
    return GitService(runner.with_cwd(Path(top)))
