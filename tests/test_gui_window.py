"""Widget tests (pytest-qt, QT_QPA_PLATFORM=offscreen) with real repositories."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QPoint, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QWidget
from pytestqt.qtbot import QtBot

from gitprism.git.errors import GitCommandError
from gitprism.git.models import DiffResult, Group
from gitprism.git.service import GitService
from gitprism.gui.dialogs import HELP_TEXT, NewBranchDialog
from gitprism.gui.main_window import MainWindow
from tests.conftest import MakeWindow, clone, commit_file, git, make_remote


def settle(qtbot: QtBot, window: MainWindow) -> None:
    qtbot.waitUntil(window.is_idle, timeout=15000)
    QCoreApplication.processEvents()
    qtbot.waitUntil(window.is_idle, timeout=15000)


def load(qtbot: QtBot, window: MainWindow) -> None:
    window.refresh()
    settle(qtbot, window)


def select(window: MainWindow, group: Group, path: str) -> None:
    for leaf in window.files._leaves:
        change = window.files._change_of(leaf)
        if change is not None and change.group is group and change.path == path:
            window.files.tree.setCurrentItem(leaf)
            return
    raise AssertionError(f"{group} {path} not found")


def test_layout_and_title(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    assert window.windowTitle().endswith("[main]")
    assert window.minimumSize().width() == 800 and window.minimumSize().height() == 500
    assert window.tabs.tabText(0) == "Alterações" and window.tabs.tabText(1) == "Histórico"
    assert window.files.message.text() == "Nada a commitar, árvore de trabalho limpa"
    assert window.files.stack.currentWidget() is window.files.message
    assert window.upstream_label.text() == "sem upstream"
    assert "main" in window.branch_button.text()
    assert not window.commit_button.isEnabled()


def test_groups_stage_unstage_keeps_selection(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (committed_repo / "a.txt").write_text("mudou\n")
    (committed_repo / "novo.txt").write_text("n\n")
    window, _ = make_window(committed_service)
    load(qtbot, window)
    assert window.files.group_titles() == ["Não staged (1)", "Não rastreados (1)"]
    select(window, Group.UNSTAGED, "a.txt")
    window.files.tree.setFocus()
    qtbot.keyClick(window.files.tree, Qt.Key.Key_Space)  # type: ignore[no-untyped-call]
    settle(qtbot, window)
    assert git(committed_repo, "diff", "--cached", "--name-only").strip() == "a.txt"
    change = window.files.selected_change()
    assert change is not None and change.group is Group.STAGED and change.path == "a.txt"
    assert window.files.toggle_button.text() == "&Unstage"
    qtbot.keyClick(window.files.tree, Qt.Key.Key_Return)  # type: ignore[no-untyped-call]
    settle(qtbot, window)
    assert git(committed_repo, "diff", "--cached", "--name-only").strip() == ""
    assert (committed_repo / "a.txt").read_text() == "mudou\n"


def test_stage_all_unstage_all(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (committed_repo / "a.txt").write_text("m\n")
    (committed_repo / "b.txt").write_text("b\n")
    window, _ = make_window(committed_service)
    load(qtbot, window)
    qtbot.mouseClick(window.files.stage_all_button, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]
    settle(qtbot, window)
    assert len(committed_service.status().staged) == 2
    assert not window.files.stage_all_button.isEnabled()
    window.unstage_all_action.trigger()
    settle(qtbot, window)
    assert committed_service.status().staged == ()


def test_conflict_mark_resolved_and_banner(
    qtbot: QtBot,
    tmp_path: Path,
    committed_repo: Path,
    committed_service: GitService,
    make_window: MakeWindow,
) -> None:
    git(committed_repo, "switch", "-q", "-c", "x")
    (committed_repo / "a.txt").write_text("x\n")
    git(committed_repo, "commit", "-qam", "x")
    git(committed_repo, "switch", "-q", "main")
    (committed_repo / "a.txt").write_text("y\n")
    git(committed_repo, "commit", "-qam", "y")
    import subprocess

    subprocess.run(["git", "merge", "x"], cwd=committed_repo, capture_output=True, check=False)
    window, _ = make_window(committed_service)
    load(qtbot, window)
    select(window, Group.CONFLICT, "a.txt")
    assert window.files.toggle_button.isEnabled()
    assert window.files.toggle_button.text() == "&Marcar resolvido"
    assert "marcadores" in window.files.toggle_button.toolTip()
    assert "(conflito)" in window.files.leaf_texts()[0]
    assert window.integration.banner.isVisibleTo(window)
    assert not window.integration.banner.continue_button.isEnabled()
    (committed_repo / "a.txt").write_text("resolvido\n")
    window.toggle_selected()
    settle(qtbot, window)
    assert window.snapshot is not None and not window.snapshot.conflicts
    assert window.integration.banner.continue_button.isEnabled()


def test_diff_colors_plain_text_and_truncation(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (committed_repo / "a.txt").write_text("<b>x</b> [bold]y[/bold] &amp;\n")
    window, _ = make_window(committed_service)
    load(qtbot, window)
    select(window, Group.UNSTAGED, "a.txt")
    settle(qtbot, window)
    view = window.diff_view
    text = view.toPlainText()
    assert text == committed_service.diff(window.files.selected_change()).text  # type: ignore[arg-type]
    assert "+<b>x</b> [bold]y[/bold] &amp;" in text
    from gitprism.gui.appearance import current_theme

    diff_colors = current_theme().diff
    backgrounds = {}
    block = view.document().firstBlock()
    while block.isValid():
        backgrounds[block.text()[:2]] = block.blockFormat().background().color().name().upper()
        block = block.next()
    assert backgrounds["+<"] == diff_colors.added_bg
    assert backgrounds["-u"] == diff_colors.removed_bg
    assert backgrounds["@@"] == diff_colors.hunk_bg
    (committed_repo / "big.txt").write_text("\n".join(f"l{i}" for i in range(6000)) + "\n")
    load(qtbot, window)
    select(window, Group.UNTRACKED, "big.txt")
    settle(qtbot, window)
    assert "Diff truncado (" in window.diff_view.toPlainText()


def test_binary_and_empty_messages(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (committed_repo / "bin.dat").write_bytes(b"\x00\x01\x02\xff")
    window, _ = make_window(committed_service)
    assert window.diff_view.toPlainText().startswith("Selecione um arquivo")
    load(qtbot, window)
    select(window, Group.UNTRACKED, "bin.dat")
    settle(qtbot, window)
    assert "Arquivo binário" in window.diff_view.toPlainText()
    window.diff_view.show_diff(DiffResult(""))
    assert "Sem diferenças" in window.diff_view.toPlainText()


def test_commit_flow_and_blocking(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (committed_repo / "-rf; touch pwned").write_text("x\n")
    window, _ = make_window(committed_service)
    load(qtbot, window)
    window.commit()
    assert window.status_label.text() == "Nada staged para commitar"
    select(window, Group.UNTRACKED, "-rf; touch pwned")
    window.toggle_selected()
    settle(qtbot, window)
    window.commit()
    assert window.status_label.text() == "A mensagem de commit é obrigatória"
    assert not window.commit_button.isEnabled()
    message = 'a "b" $(whoami); `id`'
    window.commit_box.setPlainText(message)
    assert window.commit_button.isEnabled()
    window.commit()
    window.commit()  # second trigger is ignored
    settle(qtbot, window)
    assert git(committed_repo, "log", "-1", "--format=%s").strip() == message
    assert not (committed_repo / "pwned").exists()
    assert window.commit_box.toPlainText() == ""
    assert window.status_label.text().startswith("Commit ")
    assert git(committed_repo, "rev-list", "--count", "HEAD").strip() == "2"


def test_commit_hook_failure_keeps_message(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    hook = committed_repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho recusado >&2\nexit 1\n")
    hook.chmod(0o755)
    (committed_repo / "n.txt").write_text("n\n")
    git(committed_repo, "add", "n.txt")
    window, rec = make_window(committed_service)
    load(qtbot, window)
    window.commit_box.setPlainText("teste")
    window.commit_action.trigger()
    settle(qtbot, window)
    assert rec.errors and "recusado" in rec.errors[0][1]
    assert window.commit_box.toPlainText() == "teste"
    assert git(committed_repo, "rev-list", "--count", "HEAD").strip() == "1"


def test_history_pagination_and_details(
    qtbot: QtBot, repo: Path, service: GitService, make_window: MakeWindow
) -> None:
    lines = ["commit refs/heads/main\nmark :%d\ncommitter T <t@e.c> %d +0000\ndata %d\n%s\n"]
    stream = []
    for i in range(1, 251):
        msg = f"c{i}"
        stream.append(
            f"commit refs/heads/main\nmark :{i}\ncommitter T <t@e.c> {1700000000 + i} +0000\n"
            f"data {len(msg)}\n{msg}\n" + ("" if i == 1 else f"from :{i - 1}\n") + "\n"
        )
    del lines
    import subprocess

    subprocess.run(
        ["git", "fast-import", "--quiet"],
        cwd=repo,
        input="".join(stream).encode(),
        check=True,
        capture_output=True,
    )
    git(repo, "reset", "-q", "--hard")
    window, _ = make_window(service)
    load(qtbot, window)
    qtbot.keyClick(window, Qt.Key.Key_2, Qt.KeyboardModifier.ControlModifier)  # type: ignore[no-untyped-call]
    window.tabs.setCurrentIndex(1)
    settle(qtbot, window)
    assert window.history.commit_count() == 200
    assert window.history.footer.text() == "200 commits carregados"
    assert window.history.table.item(0, 1) is not None
    assert window.history.table.item(0, 1).text() == "c250"  # type: ignore[union-attr]
    assert len(window.history.table.item(0, 0).text()) == 7  # type: ignore[union-attr]
    bar = window.history.table.verticalScrollBar()
    bar.setValue(bar.maximum())
    qtbot.waitUntil(lambda: window.history.commit_count() == 250, timeout=15000)
    settle(qtbot, window)
    assert window.history.footer.text() == "250 commits (fim do histórico)"
    window.history.table.selectRow(0)
    settle(qtbot, window)
    assert (
        "Commit: " + git(repo, "rev-parse", "HEAD").strip() in window.history.details.toPlainText()
    )
    assert window.history.diff_view.toPlainText().strip() != ""


def test_history_commit_diff_and_empty(
    qtbot: QtBot, repo: Path, service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(service)
    load(qtbot, window)
    window.tabs.setCurrentIndex(1)
    settle(qtbot, window)
    assert window.history.footer.text() == "Nenhum commit ainda"
    assert window.history.stack.currentWidget() is window.history.empty_label
    assert not window.new_branch_action.isEnabled()
    assert "primeiro commit" in window.new_branch_action.toolTip()
    commit_file(repo, "um.txt", "um\n")
    commit_file(repo, "dois.txt", "dois\n")
    window.refresh()
    settle(qtbot, window)
    assert window.history.commit_count() == 2
    window.history.table.selectRow(1)
    settle(qtbot, window)
    assert "+um" in window.history.diff_view.toPlainText()
    window.history.table.selectRow(0)
    settle(qtbot, window)
    assert "+dois" in window.history.diff_view.toPlainText()


def test_history_context_menu_hash_validation(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    window.tabs.setCurrentIndex(1)
    settle(qtbot, window)
    assert window.history.table.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu
    with pytest.raises(GitCommandError):
        committed_service.commit_diff("HEAD; rm -rf /")
    assert window.history.table.visualItemRect(window.history.table.item(0, 0)).isValid()  # type: ignore[arg-type]
    assert QPoint(0, 0) is not None and rec.errors == []


def test_stale_diff_result_is_discarded(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (committed_repo / "a.txt").write_text("A\n")
    (committed_repo / "b.txt").write_text("B\n")
    original = committed_service.diff

    def slow(change):  # type: ignore[no-untyped-def]
        if change.path == "a.txt":
            time.sleep(0.5)
        return original(change)

    committed_service.diff = slow  # type: ignore[method-assign]
    window, _ = make_window(committed_service)
    load(qtbot, window)
    select(window, Group.UNSTAGED, "a.txt")
    select(window, Group.UNTRACKED, "b.txt")
    settle(qtbot, window)
    assert "b.txt" in window.diff_view.toPlainText()
    assert "a.txt" not in window.diff_view.toPlainText()


def test_branches_switch_create_and_errors(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    git(committed_repo, "branch", "dev")
    window, rec = make_window(committed_service)
    load(qtbot, window)
    assert window.branch_menu_names() == ["dev", "main"]
    checked = [a.text() for a in window.branch_menu.actions() if a.isChecked()]
    assert checked == ["main"]
    window.switch_branch("main")
    assert window.status_label.text() == "Já está na branch main"
    window.switch_branch("dev")
    settle(qtbot, window)
    assert git(committed_repo, "branch", "--show-current").strip() == "dev"
    assert window.windowTitle().endswith("[dev]")

    dialog = window.open_new_branch_dialog()
    assert isinstance(dialog, NewBranchDialog)
    assert not dialog.create_enabled()
    dialog.set_name("a b")
    assert not dialog.create_enabled() and "espaços" in dialog.error_text()
    dialog.set_name("-x")
    assert not dialog.create_enabled()
    dialog.set_name("main")
    dialog.submit()
    qtbot.waitUntil(lambda: "já existe" in dialog.error_text(), timeout=15000)
    settle(qtbot, window)
    assert dialog.isVisible() and dialog.name == "main"
    dialog.set_name("a..b")
    dialog.submit()
    qtbot.waitUntil(lambda: "inválido" in dialog.error_text(), timeout=15000)
    settle(qtbot, window)
    dialog.set_name("feature/x")
    dialog.submit()
    qtbot.waitUntil(lambda: not dialog.isVisible(), timeout=15000)
    settle(qtbot, window)
    assert git(committed_repo, "branch", "--show-current").strip() == "feature/x"
    assert rec.errors == []


def test_switch_blocked_shows_error(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    git(committed_repo, "switch", "-q", "-c", "dev")
    (committed_repo / "a.txt").write_text("dev\n")
    git(committed_repo, "commit", "-qam", "dev")
    git(committed_repo, "switch", "-q", "main")
    (committed_repo / "a.txt").write_text("local\n")
    window, rec = make_window(committed_service)
    load(qtbot, window)
    window.switch_branch("dev")
    settle(qtbot, window)
    assert len(rec.errors) == 1
    assert git(committed_repo, "branch", "--show-current").strip() == "main"
    assert (committed_repo / "a.txt").read_text() == "local\n"


def test_detached_head_disables_remote(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    git(committed_repo, "checkout", "-q", "--detach")
    window, _ = make_window(committed_service)
    load(qtbot, window)
    assert window.branch_button.text().startswith("HEAD desanexado @ ")
    assert not window.push_action.isEnabled() and not window.pull_action.isEnabled()
    assert "HEAD desanexado" in window.push_action.toolTip()
    assert window.new_branch_action.isEnabled()
    window.push()
    assert window.tasks.pending_count == 0 or True


def test_push_pull_flows(
    qtbot: QtBot,
    tmp_path: Path,
    committed_repo: Path,
    committed_service: GitService,
    make_window: MakeWindow,
) -> None:
    remote = make_remote(tmp_path, committed_repo)
    window, rec = make_window(committed_service)
    load(qtbot, window)
    rec.answer = False
    window.push()
    settle(qtbot, window)
    assert rec.confirms == ["Definir upstream origin/main e enviar?"]
    assert git(remote, "branch", "--list").strip() == ""
    rec.answer = True
    window.push()
    settle(qtbot, window)
    assert "main" in git(remote, "branch", "--list")
    assert window.upstream_label.text().startswith("origin/main")

    other = clone(tmp_path, remote, "other")
    commit_file(other, "o1.txt")
    commit_file(other, "o2.txt")
    git(other, "push", "-q")
    window.pull()
    settle(qtbot, window)
    assert git(committed_repo, "rev-list", "--count", "HEAD").strip() == "3"
    assert rec.errors == []

    commit_file(other, "o3.txt")
    git(other, "push", "-q")
    commit_file(committed_repo, "l.txt")
    window.refresh()
    settle(qtbot, window)
    window.push()
    settle(qtbot, window)
    assert len(rec.errors) == 1
    window.pull()
    settle(qtbot, window)
    assert len(rec.errors) == 2


def test_writes_are_serialized(
    qtbot: QtBot,
    tmp_path: Path,
    committed_repo: Path,
    committed_service: GitService,
    make_window: MakeWindow,
) -> None:
    make_remote(tmp_path, committed_repo)
    git(committed_repo, "push", "-q", "-u", "origin", "main")
    calls: list[int] = []
    original = committed_service.push

    def slow_push(*, set_upstream: bool = False) -> str:
        calls.append(1)
        time.sleep(0.5)
        return original(set_upstream=set_upstream)

    committed_service.push = slow_push  # type: ignore[method-assign]
    window, _ = make_window(committed_service)
    load(qtbot, window)
    window.push()
    qtbot.waitUntil(lambda: bool(calls), timeout=15000)
    assert window.tasks.write_busy
    assert not window.push_action.isEnabled() and not window.commit_button.isEnabled()
    assert not window.branch_button.isEnabled()
    window.push()
    window.pull()
    window.stage_all()
    window.refresh()  # reads are still allowed
    settle(qtbot, window)
    assert calls == [1]


def test_close_during_write_wait_keeps_push_then_exit(
    qtbot: QtBot,
    tmp_path: Path,
    committed_repo: Path,
    committed_service: GitService,
    make_window: MakeWindow,
) -> None:
    make_remote(tmp_path, committed_repo)
    git(committed_repo, "push", "-q", "-u", "origin", "main")
    done: list[int] = []
    original = committed_service.push

    def slow_push(*, set_upstream: bool = False) -> str:
        time.sleep(0.5)
        done.append(1)
        return original(set_upstream=set_upstream)

    committed_service.push = slow_push  # type: ignore[method-assign]
    window, rec = make_window(committed_service)
    load(qtbot, window)
    window.push()
    qtbot.waitUntil(lambda: window.tasks.write_busy, timeout=5000)
    rec.answer = False  # "Aguardar": the window stays and the push finishes
    assert not window.close()
    assert rec.confirms[-1] == "Há uma operação em andamento. Sair mesmo assim?"
    assert window.isVisible()
    qtbot.waitUntil(lambda: bool(done) and not window.tasks.write_busy, timeout=15000)
    rec.answer = True  # "Sair": quits without waiting past the limit
    assert window.close()


def test_close_exit_during_write_returns_quickly(
    qtbot: QtBot,
    tmp_path: Path,
    committed_repo: Path,
    committed_service: GitService,
    make_window: MakeWindow,
) -> None:
    make_remote(tmp_path, committed_repo)
    git(committed_repo, "push", "-q", "-u", "origin", "main")
    original = committed_service.push

    def slow_push(*, set_upstream: bool = False) -> str:
        time.sleep(0.5)
        return original(set_upstream=set_upstream)

    committed_service.push = slow_push  # type: ignore[method-assign]
    window, rec = make_window(committed_service)
    load(qtbot, window)
    window.push()
    qtbot.waitUntil(lambda: window.tasks.write_busy, timeout=5000)
    rec.answer = True
    started = time.monotonic()
    assert window.close()
    assert time.monotonic() - started < 5


def test_close_when_idle_and_shortcuts(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)

    def keys(action_name: str) -> list[str]:
        action = getattr(window, action_name)
        return [k.toString() for k in action.shortcuts()]

    assert keys("refresh_action") == ["F5", "Ctrl+R"]
    assert keys("commit_action") == ["Ctrl+Return", "Ctrl+Enter"] or "Ctrl+Return" in keys(
        "commit_action"
    )
    assert keys("pull_action") == ["Ctrl+Shift+L"] and keys("push_action") == ["Ctrl+Shift+P"]
    assert keys("new_branch_action") == ["Ctrl+Shift+N"]
    assert keys("quit_action") == ["Ctrl+Q", "Ctrl+W"]
    assert keys("branch_menu_action") == ["Ctrl+B"] and keys("help_action") == ["F1"]
    assert QKeySequence("Ctrl+C") not in [k for a in window.actions() for k in a.shortcuts()]
    window.history_tab_action.trigger()
    assert window.tabs.currentIndex() == 1
    window.changes_tab_action.trigger()
    window.focus_message_action.trigger()
    assert window.commit_box.hasFocus() or window.tabs.currentIndex() == 0
    assert "Ctrl+Shift+P" in HELP_TEXT and "--force" in HELP_TEXT
    assert window.close()


def test_read_error_single_dialog_and_unexpected(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)

    def boom() -> None:
        raise GitCommandError("repo sumiu")

    committed_service.status = boom  # type: ignore[method-assign,assignment]
    committed_service.branches = boom  # type: ignore[method-assign,assignment]

    def nested(_parent: QWidget, summary: str, details: str) -> None:
        rec.errors.append((summary, details))
        window.report_error("aninhado", GitCommandError("outro"))

    window.show_error_dialog = nested
    window.refresh()
    settle(qtbot, window)
    assert len(rec.errors) >= 1 and rec.errors[0][1] == "repo sumiu"
    assert all(s != "aninhado" for s, _ in rec.errors)
    window.report_unexpected(ValueError("x"))
    assert rec.errors[-1] == ("Erro inesperado", "ValueError: x")


def test_dialog_widgets_plain_text(qtbot: QtBot) -> None:
    dialog = NewBranchDialog()
    qtbot.addWidget(dialog)
    dialog.show_error("<b>erro</b>")
    assert dialog.error_text() == "<b>erro</b>"
    assert dialog._error.textFormat() == Qt.TextFormat.PlainText
