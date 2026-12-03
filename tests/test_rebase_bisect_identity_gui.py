"""GUI for the interactive rebase, the guided bisect and the git user (offscreen)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QComboBox
from pytestqt.qtbot import QtBot

from gitprism.git.integration import Operation
from gitprism.git.rebase import RebaseAction, RebaseService
from gitprism.git.runner import GitRunner
from gitprism.git.service import GitService
from gitprism.gui.main_window import MainWindow
from gitprism.gui.rebase_ui import RebaseDialog, plan_summary
from tests.conftest import GIT, Recorder, commit_file, git

MakeWindow = Callable[[GitService], tuple[MainWindow, Recorder]]


def settle(qtbot: QtBot, window: MainWindow) -> None:
    qtbot.waitUntil(window.is_idle, timeout=15000)
    QCoreApplication.processEvents()
    qtbot.waitUntil(window.is_idle, timeout=15000)


def load(qtbot: QtBot, window: MainWindow) -> None:
    window.refresh()
    settle(qtbot, window)


def subjects(repo: Path) -> list[str]:
    return git(repo, "log", "--format=%s", "--reverse").splitlines()


@pytest.fixture
def stack(committed_repo: Path) -> Path:
    for name in ("b.txt", "c.txt", "d.txt"):
        commit_file(committed_repo, name, f"{name}\n")
    return committed_repo


@pytest.fixture(autouse=True)
def isolated_global_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = tmp_path / "global.gitconfig"
    config.write_text("[user]\n\tname = Global Nome\n\temail = global@example.com\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def open_rebase(qtbot: QtBot, window: MainWindow) -> RebaseDialog:
    window.rebase.action.trigger()
    qtbot.waitUntil(lambda: window.rebase.dialog is not None, timeout=15000)
    dialog = window.rebase.dialog
    assert dialog is not None
    return dialog


# -- rebase dialog ----------------------------------------------------------------------


def test_rebase_dialog_plan_editing(stack: Path, qtbot: QtBot) -> None:
    target = RebaseService(GitRunner(GIT, stack)).target()
    dialog = RebaseDialog(target)
    qtbot.addWidget(dialog)
    assert dialog.table.rowCount() == 4
    assert not dialog.start_button.isEnabled() and "Nenhuma mudança" in dialog.problem.text()
    assert dialog.selected_row() == 3  # the newest commit starts selected
    assert not dialog.down_button.isEnabled() and dialog.up_button.isEnabled()

    dialog.move_selected(-1)
    assert [s.full_hash for s in dialog.steps()][2] == target.commits[3].full_hash
    assert dialog.start_button.isEnabled() and dialog.problem.text() == ""
    dialog.move_selected(1)
    assert not dialog.start_button.isEnabled()  # back to the original order

    dialog.set_action(0, RebaseAction.SQUASH)
    assert not dialog.start_button.isEnabled() and "primeiro" in dialog.problem.text()
    dialog.set_action(0, RebaseAction.PICK)
    dialog.set_action(2, RebaseAction.FIXUP)
    assert dialog.start_button.isEnabled()
    combo = dialog.table.cellWidget(2, 0)
    assert isinstance(combo, QComboBox) and combo.currentData() is RebaseAction.FIXUP


def test_rebase_dialog_reword_asks_for_the_message(stack: Path, qtbot: QtBot) -> None:
    target = RebaseService(GitRunner(GIT, stack)).target()
    dialog = RebaseDialog(target)
    qtbot.addWidget(dialog)
    asked: list[tuple[str, str]] = []
    answers: list[str | None] = ["título novo\n\ncorpo", None]

    def ask(subject: str, message: str) -> str | None:
        asked.append((subject, message))
        return answers.pop(0)

    dialog.ask_message = ask
    dialog.table.selectRow(1)
    dialog.reword_selected()
    assert asked == [(target.commits[1].short_hash, "add b.txt")]
    step = dialog.steps()[1]
    assert step.action is RebaseAction.REWORD and step.message == "título novo\n\ncorpo"
    item = dialog.table.item(1, 2)
    assert item is not None and item.text().startswith("título novo")
    dialog.set_action(2, RebaseAction.REWORD)  # cancelled: nothing changes
    assert dialog.steps()[2].action is RebaseAction.PICK


def test_rebase_dialog_submit_emits_plan_and_head(stack: Path, qtbot: QtBot) -> None:
    target = RebaseService(GitRunner(GIT, stack)).target()
    dialog = RebaseDialog(target)
    qtbot.addWidget(dialog)
    dialog.set_action(1, RebaseAction.DROP)
    with qtbot.waitSignal(dialog.submitted) as blocker:
        dialog.start_button.click()
    steps, head = blocker.args
    assert head == target.head and steps[1].action is RebaseAction.DROP
    text = plan_summary(steps, target)
    assert "Descartar" in text and target.commits[1].short_hash in text


def test_rebase_dialog_notes_for_truncated_and_merge(stack: Path, qtbot: QtBot) -> None:
    service = RebaseService(GitRunner(GIT, stack))
    dialog = RebaseDialog(service.target(limit=2))
    qtbot.addWidget(dialog)
    assert dialog.table.rowCount() == 2
    labels = " ".join(label.text() for label in dialog.findChildren(type(dialog.problem)))
    assert "2 commits mais recentes" in labels


# -- rebase in the window ---------------------------------------------------------------


def test_window_rebase_reorder_and_drop(
    qtbot: QtBot, stack: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    assert "Ctrl+Alt+R" in window.rebase.action.toolTip() and window.rebase.action.isEnabled()
    dialog = open_rebase(qtbot, window)
    dialog.table.selectRow(3)
    dialog.move_selected(-1)
    dialog.set_action(0, RebaseAction.PICK)
    dialog.set_action(1, RebaseAction.DROP)  # row 1 is "add b.txt"
    dialog.start_button.click()
    settle(qtbot, window)
    assert rec.confirms and "Descartar" in rec.confirms[0] and "Reflog" in rec.confirms[0]
    assert rec.errors == []
    assert subjects(stack) == ["inicial", "add d.txt", "add c.txt"]
    assert window.integration.operation is None


def test_window_rebase_declined_confirmation_changes_nothing(
    qtbot: QtBot, stack: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    rec.answer = False
    load(qtbot, window)
    head = git(stack, "rev-parse", "HEAD").strip()
    dialog = open_rebase(qtbot, window)
    dialog.set_action(1, RebaseAction.DROP)
    dialog.start_button.click()
    settle(qtbot, window)
    assert rec.confirms and git(stack, "rev-parse", "HEAD").strip() == head


def test_window_rebase_edit_stop_shows_banner_and_continues(
    qtbot: QtBot, stack: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    dialog = open_rebase(qtbot, window)
    dialog.set_action(1, RebaseAction.EDIT)
    dialog.start_button.click()
    qtbot.waitUntil(lambda: window.integration.operation is Operation.REBASE, timeout=15000)
    settle(qtbot, window)
    banner = window.integration.banner
    assert banner.isVisible() and "Rebase" in banner.label.text()
    assert banner.continue_button.isEnabled() and not banner.resolve_button.isVisible()
    assert not window.rebase.action.isEnabled()  # no second rebase meanwhile
    assert window.amend.action.isEnabled()
    (stack / "extra.txt").write_text("e\n")
    git(stack, "add", "extra.txt")
    git(stack, "commit", "-q", "--amend", "-m", "b editado")
    banner.continue_button.click()
    qtbot.waitUntil(lambda: window.integration.operation is None, timeout=15000)
    settle(qtbot, window)
    assert subjects(stack) == ["inicial", "b editado", "add c.txt", "add d.txt"]
    assert rec.errors == [] and not banner.isVisible()


def test_window_rebase_conflict_then_abort(
    qtbot: QtBot, stack: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (stack / "a.txt").write_text("um\ndois\n")
    git(stack, "commit", "-qam", "dois")
    (stack / "a.txt").write_text("um\ndois\ntres\n")
    git(stack, "commit", "-qam", "tres")
    head = git(stack, "rev-parse", "HEAD").strip()
    window, rec = make_window(committed_service)
    load(qtbot, window)
    dialog = open_rebase(qtbot, window)
    dialog.table.selectRow(5)
    dialog.move_selected(-1)  # "tres" now comes before "dois"
    dialog.start_button.click()
    qtbot.waitUntil(lambda: window.integration.operation is Operation.REBASE, timeout=15000)
    settle(qtbot, window)
    banner = window.integration.banner
    assert banner.isVisible() and banner.resolve_button.isVisible()
    assert not banner.continue_button.isEnabled()
    rec.answer = True
    banner.abort_button.click()
    qtbot.waitUntil(lambda: window.integration.operation is None, timeout=15000)
    settle(qtbot, window)
    assert git(stack, "rev-parse", "HEAD").strip() == head
    assert not (stack / ".git" / "gitprism-rebase").exists()


def test_window_rebase_blocked_when_everything_is_published(
    qtbot: QtBot,
    tracked: tuple[Path, Path],
    service_for: Callable[[Path], GitService],
    make_window: MakeWindow,
) -> None:
    work, _remote = tracked
    window, rec = make_window(service_for(work))
    load(qtbot, window)
    window.rebase.action.trigger()
    qtbot.waitUntil(lambda: bool(rec.errors), timeout=15000)
    assert window.rebase.dialog is None and "enviados" in rec.errors[0][1]


def test_window_rebase_disabled_with_dirty_tree_reports_reason(
    qtbot: QtBot, stack: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (stack / "a.txt").write_text("sujo\n")
    window, rec = make_window(committed_service)
    load(qtbot, window)
    window.rebase.action.trigger()
    qtbot.waitUntil(lambda: bool(rec.errors), timeout=15000)
    assert "não commitadas" in rec.errors[0][1] and window.rebase.dialog is None


# -- bisect ------------------------------------------------------------------------------


@pytest.fixture
def buggy(committed_repo: Path) -> Path:
    for number in range(1, 8):
        if number == 5:
            commit_file(committed_repo, "bug.txt", "bug\n")
        else:
            commit_file(committed_repo, f"c{number}.txt")
    return committed_repo


def test_window_bisect_full_session(
    qtbot: QtBot, buggy: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    assert "Ctrl+Alt+G" in window.bisect.action.toolTip()
    window.bisect.action.trigger()
    qtbot.waitUntil(lambda: window.bisect.dialog is not None, timeout=15000)
    dialog = window.bisect.dialog
    assert dialog is not None
    qtbot.waitUntil(lambda: dialog.bad_combo.count() > 1, timeout=15000)
    assert dialog.bad_combo.currentText() == "HEAD" and dialog.start_button.isEnabled()
    dialog.start_button.click()  # no good commit yet
    assert "commit bom" in dialog.start_reason.text() and not dialog.state.active
    dialog.good_combo.setCurrentText("HEAD~7")
    dialog.start_button.click()
    qtbot.waitUntil(lambda: dialog.state.active, timeout=15000)
    settle(qtbot, window)
    assert dialog.run_box.isVisible() and not dialog.setup_box.isVisible()
    assert "Testando agora" in dialog.progress.text() and dialog.marks.count() == 2
    assert git(buggy, "branch", "--show-current").strip() == ""

    for _ in range(8):
        if dialog.state.finished:
            break
        button = dialog.bad_button if (buggy / "bug.txt").exists() else dialog.good_button
        before = len(dialog.state.marks)
        button.click()
        qtbot.waitUntil(
            lambda: len(dialog.state.marks) > before or dialog.state.finished,  # noqa: B023
            timeout=15000,
        )
        settle(qtbot, window)
    assert dialog.state.finished
    assert "add bug.txt" in dialog.result_label.text() and dialog.result_label.isVisible()
    assert not dialog.good_button.isEnabled() and dialog.copy_button.isEnabled()
    dialog.copy_button.click()
    assert QGuiApplication.clipboard().text() == dialog.state.first_bad.full_hash  # type: ignore[union-attr]

    dialog.reset_button.click()
    qtbot.waitUntil(lambda: not dialog.state.active, timeout=15000)
    settle(qtbot, window)
    assert rec.confirms and "voltar" in rec.confirms[-1]
    assert git(buggy, "branch", "--show-current").strip() == "main"
    assert rec.errors == [] and dialog.setup_box.isVisible()


def test_window_bisect_reopens_an_ongoing_session(
    qtbot: QtBot, buggy: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    git(buggy, "bisect", "start", "HEAD", "HEAD~7")
    window, _rec = make_window(committed_service)
    load(qtbot, window)
    window.bisect.action.trigger()
    qtbot.waitUntil(lambda: window.bisect.dialog is not None, timeout=15000)
    dialog = window.bisect.dialog
    assert dialog is not None
    qtbot.waitUntil(lambda: dialog.state.active, timeout=15000)
    assert dialog.good_button.isEnabled() and dialog.marks.count() == 2


def test_window_bisect_start_explains_why_it_is_blocked(
    qtbot: QtBot, buggy: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    (buggy / "a.txt").write_text("sujo\n")
    window, _rec = make_window(committed_service)
    load(qtbot, window)
    window.bisect.action.trigger()
    qtbot.waitUntil(lambda: window.bisect.dialog is not None, timeout=15000)
    dialog = window.bisect.dialog
    assert dialog is not None
    qtbot.waitUntil(lambda: "não commitadas" in dialog.start_reason.text(), timeout=15000)
    assert not dialog.start_button.isEnabled()


def test_window_bisect_invalid_refs_show_an_error(
    qtbot: QtBot, buggy: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    window.bisect.action.trigger()
    qtbot.waitUntil(lambda: window.bisect.dialog is not None, timeout=15000)
    dialog = window.bisect.dialog
    assert dialog is not None
    qtbot.waitUntil(lambda: dialog.bad_combo.count() > 1, timeout=15000)
    dialog.good_combo.setCurrentText("nao-existe")
    dialog.start_button.click()
    qtbot.waitUntil(lambda: bool(rec.errors), timeout=15000)
    assert "inválida" in rec.errors[0][1] and not dialog.state.active
    assert git(buggy, "branch", "--show-current").strip() == "main"


# -- identity ----------------------------------------------------------------------------


def open_identity(qtbot: QtBot, window: MainWindow):  # type: ignore[no-untyped-def]
    window.identity.action.trigger()
    qtbot.waitUntil(lambda: window.identity.dialog is not None, timeout=15000)
    dialog = window.identity.dialog
    assert dialog is not None
    qtbot.waitUntil(lambda: dialog.name_edit.text() != "", timeout=15000)
    return dialog


def test_window_identity_shows_and_saves_local_user(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    assert "Ctrl+Alt+U" in window.identity.action.toolTip()
    dialog = open_identity(qtbot, window)
    assert dialog.name_edit.text() == "Teste" and dialog.email_edit.text() == "teste@example.com"
    assert dialog.name_edit.placeholderText() == "Global Nome"
    assert "Teste <teste@example.com>" in dialog.summary.text()
    assert "deste repositório" in dialog.summary.text()

    dialog.email_edit.setText("sem-arroba")
    dialog.save_button.click()
    assert "inválido" in dialog.error.text()
    assert git(committed_repo, "config", "--local", "user.email").strip() == "teste@example.com"

    dialog.name_edit.setText("Ana Souza")
    dialog.email_edit.setText("ana@empresa.com")
    dialog.save_button.click()
    settle(qtbot, window)
    qtbot.waitUntil(lambda: "Ana Souza" in dialog.summary.text(), timeout=15000)
    assert git(committed_repo, "config", "--local", "user.name").strip() == "Ana Souza"
    assert rec.errors == []


def test_window_identity_clear_falls_back_to_global(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    dialog = open_identity(qtbot, window)
    assert dialog.clear_button.isEnabled()
    dialog.clear_button.click()
    qtbot.waitUntil(lambda: "global" in dialog.summary.text(), timeout=15000)
    settle(qtbot, window)
    assert rec.confirms and "configuração global" in rec.confirms[-1]
    assert dialog.name_edit.text() == "" and not dialog.clear_button.isEnabled()
    assert "Global Nome" in dialog.summary.text()
    assert "user." not in git(committed_repo, "config", "--local", "--list")


def test_window_identity_declined_clear_keeps_values(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    rec.answer = False
    load(qtbot, window)
    dialog = open_identity(qtbot, window)
    dialog.clear_button.click()
    settle(qtbot, window)
    assert rec.confirms
    assert git(committed_repo, "config", "--local", "user.name").strip() == "Teste"
