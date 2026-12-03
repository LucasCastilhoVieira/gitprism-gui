"""Tools menu, Tools window and command palette (catalog, search and GUI)."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from pytestqt.qtbot import QtBot

from gitprism.git.service import GitService
from gitprism.gui import shortcuts
from gitprism.gui.main_window import MainWindow
from gitprism.gui.tools_catalog import (
    GENERAL,
    TOOL_GROUPS,
    TOOLS,
    ToolEntry,
    normalize,
    score,
    search,
)
from gitprism.gui.tools_ui import CommandPalette, ToolsDialog, menu_text
from tests.conftest import Recorder

MakeWindow = Callable[[GitService], tuple[MainWindow, Recorder]]


def settle(qtbot: QtBot, window: MainWindow) -> None:
    qtbot.waitUntil(window.is_idle, timeout=15000)
    QCoreApplication.processEvents()
    qtbot.waitUntil(window.is_idle, timeout=15000)


def load(qtbot: QtBot, window: MainWindow) -> None:
    window.refresh()
    settle(qtbot, window)


def fake_entries(qtbot: QtBot) -> list[ToolEntry]:
    """Every catalog entry bound to a throwaway action."""
    return [ToolEntry(info, QAction(info.title)) for info in (*TOOLS, *GENERAL)]


def ids(entries: list[ToolEntry]) -> list[str]:
    return [e.info.id for e in entries]


# -- catalog ------------------------------------------------------------------------------


def test_catalog_ids_are_unique_and_exist_in_the_shortcut_table() -> None:
    all_ids = [info.id for info in (*TOOLS, *GENERAL)]
    assert len(all_ids) == len(set(all_ids))
    for info in (*TOOLS, *GENERAL):
        assert shortcuts.get(info.id) is not None
        assert info.title and info.short
    for info in TOOLS:
        assert info.description.endswith("."), info.id
        assert info.group in TOOL_GROUPS
        assert len(info.short) <= 60 and len(info.description) <= 100, info.id
    for group in TOOL_GROUPS:
        assert any(info.group == group for info in TOOLS), group


def test_every_ferramenta_shortcut_of_the_readme_is_in_the_catalog() -> None:
    tool_ids = {info.id for info in TOOLS}
    for wanted in ("cherry_pick", "merge", "stash", "branches", "fetch", "undo_commit",
                   "amend_commit", "reflog", "compare", "conflicts", "rebase", "bisect",
                   "identity"):  # fmt: skip
        assert wanted in tool_ids, wanted


def test_normalize_drops_accents_and_case() -> None:
    assert normalize("Reescrever HISTÓRICO ção") == "reescrever historico cao"


@pytest.mark.parametrize(
    ("query", "first"),
    [
        ("bug", "bisect"),
        ("quebrou", "bisect"),
        ("culpado", "bisect"),
        ("squash", "rebase"),
        ("mesclar", "merge"),
        ("cherry", "cherry_pick"),
        ("stash", "stash"),
        ("email", "identity"),
        ("conflito", "conflicts"),
        ("amend", "amend_commit"),
        ("recuperar", "reflog"),
    ],
)
def test_search_finds_a_tool_by_what_it_does(query: str, first: str, qtbot: QtBot) -> None:
    found = ids(search(fake_entries(qtbot), query))
    assert found and found[0] == first, found


def test_search_ignores_accents_and_matches_several_words(qtbot: QtBot) -> None:
    entries = fake_entries(qtbot)
    assert ids(search(entries, "REESCREVER historico"))[0] == "rebase"
    assert ids(search(entries, "reescrevér"))[:1] == ["rebase"]
    assert "merge" in ids(search(entries, "juntar branch"))
    assert ids(search(entries, "juntar branch"))[0] == "merge"
    assert search(entries, "zzzzqq") == []


def test_search_empty_query_keeps_catalog_order(qtbot: QtBot) -> None:
    entries = fake_entries(qtbot)
    assert search(entries, "") == entries
    assert search(entries, "   ") == entries


def test_search_ranks_title_before_description_and_allows_typos_by_subsequence(
    qtbot: QtBot,
) -> None:
    entries = fake_entries(qtbot)
    undo = ids(search(entries, "desfazer"))
    assert undo[0] == "undo_commit" and "reflog" in undo  # title first, keyword second
    assert ids(search(entries, "cherpk"))[:1] == ["cherry_pick"]  # letters in order
    info = next(i for i in TOOLS if i.id == "stash")
    assert score(info, "stash") == 0 and score(info, "xyz") is None


# -- menu ---------------------------------------------------------------------------------


def test_menu_is_grouped_with_titles_descriptions_and_shortcuts(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    menu = window.integration.menu
    sections = [a.text() for a in window.tools.headers]
    assert sections == [*TOOL_GROUPS, "Operação em andamento"]
    for header in window.tools.headers:
        assert not header.isEnabled() and header.font().bold() and header in menu.actions()
    items = window.tools.menu_actions()
    assert len(items) == len(TOOLS)
    texts = [a.text() for a in items]
    for info in TOOLS:
        line = next(t for t in texts if info.title in t)
        assert info.short in line
        assert not info.keys or line.endswith(f"\t{info.keys}")
    # Order inside the menu follows the groups.
    in_menu = [p.entry.info.id for p in window.tools._proxies]  # noqa: SLF001
    assert in_menu == [info.id for info in TOOLS]
    top = [a for a in menu.actions() if not a.isSeparator()][:2]
    assert [a.text() for a in top] == ["Todas as ferramentas…", "Buscar ação…"]
    assert "Ctrl+Shift+T" in window.tools.window_action.toolTip()
    assert "Ctrl+K" in window.tools.palette_action.toolTip()
    tip = window.integration.button.toolTip()
    assert "Ctrl+Shift+T" in tip and "Ctrl+K" in tip


def test_menu_items_mirror_state_and_explain_why_disabled(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    proxies = {p.entry.info.id: p for p in window.tools._proxies}  # noqa: SLF001
    cherry = proxies["cherry_pick"]
    assert cherry.action.isEnabled() and "Copia um commit" in cherry.action.toolTip()
    window.integration.cherry_pick_action.setEnabled(False)
    window.integration.cherry_pick_action.setToolTip("Termine a operação em andamento")
    assert not cherry.action.isEnabled()
    assert cherry.action.toolTip() == "Termine a operação em andamento"
    window.integration.cherry_pick_action.setEnabled(True)
    assert cherry.action.isEnabled() and "Copia um commit" in cherry.action.toolTip()


def test_menu_item_runs_the_original_action(qtbot: QtBot) -> None:
    from PySide6.QtWidgets import QMenu, QWidget

    from gitprism.gui.tools_ui import ToolsController

    parent = QWidget()
    qtbot.addWidget(parent)
    runs: list[str] = []
    action = QAction("Bisect", parent)
    action.triggered.connect(lambda _c=False: runs.append("bisect"))
    entry = ToolEntry(next(i for i in TOOLS if i.id == "bisect"), action)
    controller = ToolsController(parent, entries=lambda: [entry])
    menu = QMenu(parent)
    controller.populate_menu(menu, ())
    (proxy,) = controller.menu_actions()
    proxy.trigger()
    assert runs == ["bisect"]
    action.setEnabled(False)
    assert not proxy.isEnabled()
    proxy.trigger()
    assert runs == ["bisect"]


# -- tools window ------------------------------------------------------------------------


def test_tools_window_has_a_card_per_tool_grouped(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    dialog = window.tools.open_window()
    qtbot.addWidget(dialog)
    assert len(dialog.cards) == len(TOOLS) == len(dialog.visible_cards())
    bisect = next(c for c in dialog.cards if c.entry.info.id == "bisect")
    assert "bug" in bisect.description.text().lower() and bisect.keys.text() == "Ctrl+Alt+G"
    assert bisect.button.isEnabled() and not bisect.reason.isVisibleTo(dialog)
    assert [h.text() for h in dialog._headings.values() if h.isVisibleTo(dialog)] == list(  # noqa: SLF001
        TOOL_GROUPS
    )


def test_tools_window_search_filters_cards_and_groups(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    dialog = window.tools.open_window()
    qtbot.addWidget(dialog)
    dialog.search_edit.setText("bug")
    assert [c.entry.info.id for c in dialog.visible_cards()] == ["bisect"]
    shown = [g for g, h in dialog._headings.items() if h.isVisibleTo(dialog)]  # noqa: SLF001
    assert shown == ["Investigar"]
    dialog.search_edit.setText("zzzz")
    assert dialog.visible_cards() == [] and dialog.empty.isVisibleTo(dialog)
    dialog.search_edit.clear()
    assert len(dialog.visible_cards()) == len(TOOLS) and not dialog.empty.isVisibleTo(dialog)
    dialog.search_edit.setText("desfazer")
    assert dialog.visible_cards()[0].entry.info.id == "undo_commit"


def test_tools_window_opens_a_tool_and_closes(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    dialog = window.tools.open_window()
    card = next(c for c in dialog.cards if c.entry.info.id == "bisect")
    card.button.click()
    assert window.tools.window_dialog is None
    qtbot.waitUntil(lambda: window.bisect.dialog is not None, timeout=15000)
    assert rec.errors == []


def test_tools_window_shows_the_reason_when_unavailable(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    window.integration.cherry_pick_action.setEnabled(False)
    window.integration.cherry_pick_action.setToolTip("Termine a operação em andamento")
    dialog = window.tools.open_window()
    qtbot.addWidget(dialog)
    card = next(c for c in dialog.cards if c.entry.info.id == "cherry_pick")
    assert not card.button.isEnabled()
    assert card.reason.isVisibleTo(dialog) and "Termine" in card.reason.text()
    window.integration.cherry_pick_action.setEnabled(True)  # live update
    assert card.button.isEnabled() and not card.reason.isVisibleTo(dialog)


def test_shortcut_opens_the_tools_window(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    window.tools.window_action.trigger()
    assert window.tools.window_dialog is not None
    window.tools.window_dialog.close()
    window.tools.palette_action.trigger()
    assert window.tools.palette_dialog is not None


# -- palette -------------------------------------------------------------------------------


def test_palette_lists_everything_and_filters(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, _ = make_window(committed_service)
    load(qtbot, window)
    palette = window.tools.open_palette()
    qtbot.addWidget(palette)
    assert palette.list.count() == len(TOOLS) + len(GENERAL)
    palette.edit.setText("push")
    entry = palette.current_entry()
    assert entry is not None and entry.info.id == "push"
    palette.edit.setText("bug")
    assert palette.list.count() == 1 and "Bisect guiado" in palette.list.item(0).text()
    assert "[Ctrl+Alt+G]" in palette.list.item(0).text()


def test_palette_enter_runs_the_selected_action(
    qtbot: QtBot, committed_service: GitService, make_window: MakeWindow
) -> None:
    window, rec = make_window(committed_service)
    load(qtbot, window)
    palette = window.tools.open_palette()
    QTest.keyClicks(palette.edit, "bisect")
    QTest.keyClick(palette.edit, Qt.Key.Key_Return)
    assert window.tools.palette_dialog is None
    qtbot.waitUntil(lambda: window.bisect.dialog is not None, timeout=15000)
    assert rec.errors == []


def test_palette_arrows_move_and_skip_disabled_items(qtbot: QtBot) -> None:
    entries = [
        ToolEntry(next(i for i in TOOLS if i.id == "merge"), QAction("a")),
        ToolEntry(next(i for i in TOOLS if i.id == "rebase"), QAction("b")),
        ToolEntry(next(i for i in TOOLS if i.id == "bisect"), QAction("c")),
    ]
    entries[1].action.setEnabled(False)
    entries[1].action.setToolTip("HEAD desanexado")
    palette = CommandPalette(entries)
    qtbot.addWidget(palette)
    palette.show()
    palette.edit.setFocus()
    assert palette.list.currentRow() == 0
    QTest.keyClick(palette.edit, Qt.Key.Key_Down)
    assert palette.list.currentRow() == 2  # the disabled row is skipped
    QTest.keyClick(palette.edit, Qt.Key.Key_Down)
    assert palette.list.currentRow() == 0  # wraps
    QTest.keyClick(palette.edit, Qt.Key.Key_Up)
    assert palette.list.currentRow() == 2
    disabled = palette.list.item(1)
    assert disabled is not None and "HEAD desanexado" in disabled.toolTip()


def test_palette_does_not_run_a_disabled_action(qtbot: QtBot) -> None:
    action = QAction("rebase")
    runs: list[int] = []
    action.triggered.connect(lambda _c=False: runs.append(1))
    action.setEnabled(False)
    palette = CommandPalette([ToolEntry(next(i for i in TOOLS if i.id == "rebase"), action)])
    qtbot.addWidget(palette)
    palette.edit.setText("rebase")
    assert palette.current_entry() is None
    palette.run_current()
    assert runs == []


def test_palette_finds_nothing_for_gibberish(qtbot: QtBot) -> None:
    palette = CommandPalette(fake_entries(qtbot))
    qtbot.addWidget(palette)
    palette.edit.setText("qqqqzz")
    assert palette.list.count() == 0 and palette.current_entry() is None


def test_menu_text_format() -> None:
    info = next(i for i in TOOLS if i.id == "bisect")
    entry = ToolEntry(info, QAction("x"))
    text = menu_text(entry)
    assert text == "🔍  Bisect guiado  ·  achar o commit que introduziu um bug\tCtrl+Alt+G"


def test_tools_dialog_ignores_general_entries(qtbot: QtBot) -> None:
    dialog = ToolsDialog(fake_entries(qtbot))
    qtbot.addWidget(dialog)
    assert len(dialog.cards) == len(TOOLS)
