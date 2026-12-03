"""Themes, VS Code-style diff and visible buttons."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from gitprism.git.models import DiffResult
from gitprism.git.service import GitService
from gitprism.gui.appearance import appearance, build_stylesheet, current_theme
from gitprism.gui.diff_format import LineKind, build_segments
from gitprism.gui.diff_render import render_lines, word_changes
from gitprism.gui.diffview import DiffView, line_runs
from gitprism.gui.main_window import MainWindow
from gitprism.gui.theme import DARK, LIGHT, Theme, contrast

DIFF = """diff --git a/x.py b/x.py
index 1..2 100644
--- a/x.py
+++ b/x.py
@@ -10,4 +10,4 @@ def f
 def main():
-    print('oi')  # c
+    print('olá')  # c
--- sql
 return 1
\\ No newline at end of file
"""


@pytest.fixture(autouse=True)
def _light_theme() -> Iterator[None]:
    yield
    if appearance().started:
        appearance().set_mode("light")


@pytest.mark.parametrize("theme", [LIGHT, DARK], ids=["light", "dark"])
def test_theme_contrast_aa(theme: Theme) -> None:
    pairs = [
        (theme.text, theme.panel),
        (theme.text, theme.window),
        (theme.text_secondary, theme.panel),
        (theme.selection_fg, theme.selection_bg),
        (theme.primary_fg, theme.primary_bg),
        (theme.danger_fg, theme.danger_bg),
        (theme.secondary_fg, theme.secondary_bg),
        (theme.error, theme.panel),
        (theme.warning, theme.panel),
        (theme.tooltip_fg, theme.tooltip_bg),
        (theme.diff.gutter_fg, theme.diff.gutter_bg),
        (theme.diff.gutter_fg, theme.diff.gutter_added_bg),
        (theme.diff.gutter_fg, theme.diff.gutter_removed_bg),
        (theme.diff.hunk_fg, theme.diff.hunk_bg),
        (theme.diff.file_fg, theme.diff.file_bg),
        (theme.diff.header_fg, theme.diff.context_bg),
        (theme.diff.search_fg, theme.diff.search_bg),
        (theme.diff.search_current_fg, theme.diff.search_current_bg),
    ]
    pairs += [(color, theme.panel) for color in theme.status.values()]
    syntax = theme.syntax
    for background in (theme.diff.context_bg, theme.diff.added_bg, theme.diff.removed_bg):
        for color in vars(syntax).values():
            pairs.append((color, background))
    for background in (theme.diff.added_word_bg, theme.diff.removed_word_bg):
        pairs.append((syntax.text, background))
    low = [(fg, bg, round(contrast(fg, bg), 2)) for fg, bg in pairs if contrast(fg, bg) < 4.5]
    assert low == []


def test_stylesheet_uses_only_tokens() -> None:
    sheet = build_stylesheet(DARK)
    assert DARK.primary_bg in sheet and LIGHT.primary_bg not in sheet


def test_render_lines_numbers_and_kinds() -> None:
    lines = render_lines(build_segments(DiffResult(DIFF)))
    by_text = {line.text: line for line in lines}
    assert by_text["@@ -10,4 +10,4 @@ def f"].kind is LineKind.HUNK
    assert by_text[" def main():"].old_no == 10 and by_text[" def main():"].new_no == 10
    removed = by_text["-    print('oi')  # c"]
    added = by_text["+    print('olá')  # c"]
    assert (removed.kind, removed.old_no, removed.new_no) == (LineKind.REMOVED, 11, None)
    assert (added.kind, added.old_no, added.new_no) == (LineKind.ADDED, None, 11)
    # Inside the hunk, "--- sql" is a removed line, not a header.
    assert by_text["--- sql"].kind is LineKind.REMOVED and by_text["--- sql"].old_no == 12
    assert by_text[" return 1"].old_no == 13 and by_text[" return 1"].new_no == 12
    assert by_text["\\ No newline at end of file"].old_no is None
    assert by_text["diff --git a/x.py b/x.py"].kind is LineKind.HEADER


def test_word_highlight_and_syntax() -> None:
    lines = render_lines(build_segments(DiffResult(DIFF)))
    removed = next(line for line in lines if line.text.startswith("-    print"))
    added = next(line for line in lines if line.text.startswith("+    print"))
    assert [removed.text[a:b] for a, b in removed.words] == ["oi"]
    assert [added.text[a:b] for a, b in added.words] == ["olá"]
    roles = {added.text[s.start : s.end]: s.role for s in added.syntax}
    assert roles["print"] == "function" and roles["# c"] == "comment"
    runs = line_runs(added)
    assert "".join(added.text[a:b] for a, b, _r, _w in runs) == added.text


def test_word_changes_skips_unrelated_lines() -> None:
    assert word_changes("alpha beta gamma", "zzz") == ((), ())


def test_no_syntax_for_unknown_extension() -> None:
    text = "diff --git a/x.zzz b/x.zzz\n--- a/x.zzz\n+++ b/x.zzz\n@@ -0,0 +1 @@\n+def x\n"
    lines = render_lines(build_segments(DiffResult(text)))
    assert all(not line.syntax for line in lines)


def test_diff_view_plain_text_and_gutter(qtbot: QtBot) -> None:
    view = DiffView("vazio")
    qtbot.addWidget(view)
    text = DIFF.replace("print('olá')", "print('<b>x</b> &amp;')")
    view.show_diff(DiffResult(text))
    assert view.toPlainText() == text
    assert view.gutter_width() > 0
    assert [line.new_no for line in view.lines if line.kind is LineKind.ADDED] == [11]
    view.show_info("nada")
    assert view.gutter_width() == 0


def test_theme_switch_restyles_diff(qtbot: QtBot) -> None:
    view = DiffView("vazio")
    qtbot.addWidget(view)
    appearance().start()
    appearance().set_mode("light")
    view.show_diff(DiffResult(DIFF))
    block = view.document().findBlockByNumber(6)
    assert block.text().startswith("-")
    assert block.blockFormat().background().color().name().upper() == LIGHT.diff.removed_bg
    appearance().set_mode("dark")
    assert current_theme() is DARK
    block = view.document().findBlockByNumber(6)
    assert block.blockFormat().background().color().name().upper() == DARK.diff.removed_bg
    assert view.toPlainText() == DIFF


def test_invalid_mode_rejected() -> None:
    with pytest.raises(ValueError):
        appearance().set_mode("roxo")


def test_buttons_bound_to_actions(
    qtbot: QtBot, committed_repo: Path, committed_service: GitService
) -> None:
    window = MainWindow(committed_service)
    qtbot.addWidget(window)
    assert window.help_button.defaultAction() is window.help_action
    assert window.folder_button.defaultAction() is window.daily.open_folder_action
    assert window.discard_button.defaultAction() is window.daily.discard_action
    assert window.discard_button.property("variant") == "danger"
    assert window.commit_button.property("variant") == "primary"
    assert "Ctrl+Shift+O" in window.folder_button.toolTip()
    assert "F1" in window.help_button.toolTip()
    window.theme_actions["dark"].trigger()
    assert appearance().mode == "dark" and window.theme_actions["dark"].isChecked()
    assert window.theme_button.toolTip() == "Aparência: Escuro"
    window.theme_actions["light"].trigger()
    assert current_theme() is LIGHT
