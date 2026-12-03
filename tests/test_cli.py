from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

import gitprism


def run_main(cwd: Path, env_path: str | None = None) -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(cwd), "PATH": env_path if env_path is not None else ""}
    return subprocess.run(
        [sys.executable, "-m", "gitprism"],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=30,
    )


def test_git_missing_exit_1(tmp_path: Path) -> None:
    result = run_main(tmp_path, env_path="")
    assert result.returncode == 1
    assert "git" in result.stderr


def test_outside_repo_exit_2(tmp_path: Path) -> None:
    import os

    result = run_main(tmp_path, env_path=os.environ["PATH"])
    assert result.returncode == 2
    assert "gitprism: não é um repositório git" in result.stderr


def test_no_shell_and_subprocess_only_in_runner() -> None:
    root = Path(gitprism.__file__).parent
    offenders: list[str] = []
    for path in root.rglob("*.py"):
        text = path.read_text()
        if re.search(r"shell\s*=\s*True|os\.system|os\.popen", text):
            offenders.append(f"{path}: shell")
        if "import subprocess" in text and path.name != "runner.py":
            offenders.append(f"{path}: subprocess")
    assert offenders == []


@pytest.mark.parametrize("flag", ["--force", "--no-verify", "--force-with-lease"])
def test_forbidden_flags_absent(flag: str) -> None:
    root = Path(gitprism.__file__).parent
    for path in root.rglob("*.py"):
        assert f'"{flag}"' not in path.read_text()


def test_amend_flag_only_in_amend_module() -> None:
    root = Path(gitprism.__file__).parent
    users = {p.name for p in root.rglob("*.py") if '"--amend"' in p.read_text()}
    assert users == {"amend.py"}
