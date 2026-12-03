"""QA checks against gitprism-gui-spec.md (CA-02, CA-04, CA-41, CA-46)."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "gitprism"


def _run_cli(cwd: Path, env_extra: dict[str, str], drop: tuple[str, ...]) -> tuple[int, str, str]:
    env = {k: v for k, v in os.environ.items() if k not in drop}
    env.update(env_extra)
    proc = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "gitprism"],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


def test_ca02_only_pyside6_runtime_dependency() -> None:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    deps = re.search(r"^dependencies = \[(.*?)\]", text, re.S | re.M)
    assert deps is not None
    assert re.findall(r'"([^"]+)"', deps.group(1)) and "PySide6>=6." in deps.group(1)
    assert "textual" not in text.lower()


def test_ca41_architecture_boundaries() -> None:
    for path in (SRC / "git").glob("*.py"):
        assert not re.search(r"PySide6|gitprism\.gui", path.read_text(encoding="utf-8")), path
    for path in SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "shell=True" not in text and "os.system" not in text, path
        assert "os.popen" not in text and "QProcess" not in text, path
        if path != SRC / "git" / "runner.py":
            assert not re.search(r"^\s*(import|from)\s+subprocess", text, re.M), path


def test_ca46_readme_describes_gui_not_tui() -> None:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "textual" not in text.lower() and "TUI" not in text
    assert "Ctrl+Shift+P".lower() in text.lower()
    assert "`q` / `ctrl+c`" not in text


def test_ca04_invalid_display_single_clear_line(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)  # noqa: S607
    code, _out, err = _run_cli(
        tmp_path,
        {"DISPLAY": ":99"},
        ("WAYLAND_DISPLAY", "QT_QPA_PLATFORM", "DISPLAY"),
    )
    lines = [line for line in err.splitlines() if line.strip()]
    assert code == 1 and "Traceback" not in err
    assert len(lines) == 1 and lines[0].startswith("gitprism:"), err


def test_ca03_no_display_message_exact(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)  # noqa: S607
    code, _out, err = _run_cli(tmp_path, {}, ("DISPLAY", "WAYLAND_DISPLAY", "QT_QPA_PLATFORM"))
    assert code == 1
    assert err.strip() == (
        "gitprism: nenhum display gráfico disponível "
        "(defina DISPLAY ou WAYLAND_DISPLAY). Execute em uma sessão gráfica."
    )


def test_ca05_outside_repo_exit_2(tmp_path: Path) -> None:
    code, _out, err = _run_cli(
        tmp_path, {"GIT_CEILING_DIRECTORIES": str(tmp_path.parent)}, ("GIT_DIR",)
    )
    assert code == 2 and "não é um repositório git" in err
