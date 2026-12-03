from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QCoreApplication
from pytestqt.qtbot import QtBot

from gitprism.git.models import Group
from gitprism.git.service import GitService
from gitprism.gui.file_editor import (
    MSG_BINARY,
    MSG_CHANGED,
    MSG_NOT_UTF8,
    EditError,
    load_text_file,
    save_text_file,
)
from gitprism.gui.main_window import MainWindow
from tests.conftest import Recorder


def test_load_and_save_keep_crlf_and_detect_changes(tmp_path: Path) -> None:
    path = tmp_path / "a.txt"
    path.write_bytes(b"um\r\ndois\r\n")
    loaded = load_text_file(path)
    assert loaded.text == "um\ndois\n" and loaded.crlf
    saved = save_text_file(loaded, "um\ntres\n")
    assert path.read_bytes() == b"um\r\ntres\r\n"
    path.write_bytes(b"outro programa\n")
    try:
        save_text_file(saved, "x\n")
    except EditError as exc:
        assert str(exc) == MSG_CHANGED
    else:
        raise AssertionError("must refuse to overwrite a changed file")
    assert path.read_bytes() == b"outro programa\n"


def test_load_refuses_binary_and_non_utf8(tmp_path: Path) -> None:
    (tmp_path / "b.bin").write_bytes(b"\x00\x01")
    (tmp_path / "l.txt").write_bytes("ação".encode("latin-1"))
    for name, message in (("b.bin", MSG_BINARY), ("l.txt", MSG_NOT_UTF8)):
        try:
            load_text_file(tmp_path / name)
        except EditError as exc:
            assert str(exc) == message
        else:
            raise AssertionError(name)


def _select(window: MainWindow, group: Group, path: str) -> None:
    for leaf in window.files._leaves:
        change = window.files._change_of(leaf)
        if change is not None and change.group is group and change.path == path:
            window.files.tree.setCurrentItem(leaf)
            return
    raise AssertionError(f"{group} {path} not found")


def test_edit_mode_saves_file_and_returns_to_diff(
    qtbot: QtBot,
    committed_repo: Path,
    committed_service: GitService,
    make_window: Callable[[GitService], tuple[MainWindow, Recorder]],
) -> None:
    (committed_repo / "a.txt").write_text("um\nmudou\n")
    window, rec = make_window(committed_service)
    window.refresh()
    qtbot.waitUntil(window.is_idle, timeout=15000)
    _select(window, Group.UNSTAGED, "a.txt")
    qtbot.waitUntil(window.is_idle, timeout=15000)
    assert window.edit.action.isEnabled()
    window.edit.action.trigger()
    assert window.edit.editing and window.diff_stack.currentWidget() is window.edit.editor
    assert not window.files.isEnabled()
    window.edit.editor.edit.setPlainText("um\neditado aqui\n")
    assert window.edit.has_unsaved
    window.edit.save_action.trigger()
    assert (committed_repo / "a.txt").read_text() == "um\neditado aqui\n"
    assert not window.edit.has_unsaved
    qtbot.waitUntil(window.is_idle, timeout=15000)
    QCoreApplication.processEvents()
    window.edit.action.trigger()  # back to the diff
    assert not window.edit.editing and window.files.isEnabled()
    assert window.diff_stack.currentWidget() is window.diff_pane
    qtbot.waitUntil(lambda: "editado aqui" in window.diff_view.toPlainText(), timeout=15000)
    assert rec.errors == []


def test_edit_mode_asks_before_discarding(
    qtbot: QtBot,
    committed_repo: Path,
    committed_service: GitService,
    make_window: Callable[[GitService], tuple[MainWindow, Recorder]],
) -> None:
    (committed_repo / "a.txt").write_text("um\nx\n")
    window, rec = make_window(committed_service)
    window.refresh()
    qtbot.waitUntil(window.is_idle, timeout=15000)
    _select(window, Group.UNSTAGED, "a.txt")
    window.edit.open()
    window.edit.editor.edit.setPlainText("perdido")
    rec.answer = False
    assert window.edit.close() is False and window.edit.editing
    rec.answer = True
    assert window.edit.close() is True and not window.edit.editing
    assert (committed_repo / "a.txt").read_text() == "um\nx\n"


def test_edit_disabled_for_missing_file_and_without_selection(
    qtbot: QtBot,
    committed_repo: Path,
    committed_service: GitService,
    make_window: Callable[[GitService], tuple[MainWindow, Recorder]],
) -> None:
    (committed_repo / "a.txt").unlink()
    window, _rec = make_window(committed_service)
    assert not window.edit.action.isEnabled()
    window.refresh()
    qtbot.waitUntil(window.is_idle, timeout=15000)
    _select(window, Group.UNSTAGED, "a.txt")
    assert not window.edit.action.isEnabled()
    assert "não existe" in window.edit.action.toolTip()
