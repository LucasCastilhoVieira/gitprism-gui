from __future__ import annotations

from pathlib import Path

import pytest

from gitprism.git.errors import (
    GitCommandError,
    GitNotFoundError,
    GitTimeoutError,
    GitVersionError,
)
from gitprism.git.runner import (
    MAX_ERROR_CHARS,
    GitRunner,
    check_git_version,
    locate_git,
    truncate_error,
)
from tests.conftest import GIT


def test_run_ok(tmp_path: Path) -> None:
    result = GitRunner(GIT, tmp_path).run(["--version"])
    assert result.returncode == 0
    assert "git version" in result.stdout


def test_run_failure_raises_with_stderr(tmp_path: Path) -> None:
    with pytest.raises(GitCommandError) as info:
        GitRunner(GIT, tmp_path).run(["rev-parse", "--verify", "naoexiste"])
    assert info.value.returncode != 0
    assert info.value.message


def test_ok_codes_allow_nonzero(tmp_path: Path) -> None:
    result = GitRunner(GIT, tmp_path).run(["config", "--get", "nope.nope"], ok_codes=(0, 1))
    assert result.returncode == 1


def test_timeout(tmp_path: Path) -> None:
    script = tmp_path / "slow.sh"
    script.write_text("#!/bin/sh\nsleep 5\n")
    script.chmod(0o755)
    with pytest.raises(GitTimeoutError, match="tempo limite"):
        GitRunner(str(script), tmp_path).run([], timeout=0.3)


def test_missing_binary(tmp_path: Path) -> None:
    with pytest.raises(GitCommandError):
        GitRunner(str(tmp_path / "nao-existe"), tmp_path).run(["status"])


def test_truncate_error() -> None:
    assert len(truncate_error("x" * 5000)) == MAX_ERROR_CHARS + 1
    assert truncate_error("  curto \n") == "curto"


def test_locate_git_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "")
    with pytest.raises(GitNotFoundError):
        locate_git()


def test_version_ok(tmp_path: Path) -> None:
    assert check_git_version(GitRunner(GIT, tmp_path)) >= (2, 23)


def _fake_git(tmp_path: Path, output: str) -> GitRunner:
    script = tmp_path / "fakegit.sh"
    script.write_text(f"#!/bin/sh\necho '{output}'\n")
    script.chmod(0o755)
    return GitRunner(str(script), tmp_path)


def test_version_too_old(tmp_path: Path) -> None:
    with pytest.raises(GitVersionError, match="2.23"):
        check_git_version(_fake_git(tmp_path, "git version 2.20.1"))


def test_version_unparseable(tmp_path: Path) -> None:
    with pytest.raises(GitVersionError):
        check_git_version(_fake_git(tmp_path, "banana"))
