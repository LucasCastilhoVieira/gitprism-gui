"""Visible buttons bound to the same `QAction`s as the shortcuts.

A button created with `action_button` uses `setDefaultAction`: text, tooltip
(with the shortcut) and enabled state always match the action.
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QHBoxLayout, QToolButton, QWidget

# Short label (with a symbol) shown on buttons; menus keep the action text.
BUTTON_TEXT = {
    "refresh": "↻ Atualizar",
    "pull": "↓ Pull",
    "fetch": "⟳ Fetch",
    "push": "↑ Push",
    "new_branch": "+ Nova branch",
    "open_folder": "↗ Abrir pasta",
    "help": "? Atalhos",
    "copy_hash": "⧉ Copiar hash",
    "copy_short_hash": "⧉ Hash curto",
    "copy_path": "⧉ Copiar caminho",
    "open_file": "↗ Abrir",
    "discard": "⌫ Descartar…",
    "find_in_diff": "⌕ Buscar no diff",
    "next_file": "▼ Próximo",
    "previous_file": "▲ Anterior",
    "stage_all": "⇊ Stage tudo",
    "unstage_all": "⇈ Unstage tudo",
    "undo_commit": "↶ Desfazer último commit",
    "blame": "☰ Blame",
    "file_version": "▤ Ver nesta versão",
    "conflicts": "⚔ Resolver conflitos",
}


def label_action(action: QAction, shortcut_id: str) -> QAction:
    """Set the short text used by buttons (`iconText`)."""
    text = BUTTON_TEXT.get(shortcut_id)
    if text is not None:
        action.setIconText(text)
    return action


def action_button(
    action: QAction, parent: QWidget, *, variant: str | None = None, name: str | None = None
) -> QToolButton:
    button = QToolButton(parent)
    button.setDefaultAction(action)
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
    button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    button.setAccessibleName(name or action.text().replace("&", ""))
    if variant is not None:
        button.setProperty("variant", variant)
    return button


def action_bar(parent: QWidget, left: Sequence[QWidget], right: Sequence[QWidget] = ()) -> QWidget:
    """Horizontal strip with buttons on the left and on the right."""
    bar = QWidget(parent)
    bar.setObjectName("ActionBar")
    bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    layout = QHBoxLayout(bar)
    layout.setContentsMargins(4, 3, 4, 3)
    layout.setSpacing(4)
    for widget in left:
        layout.addWidget(widget)
    layout.addStretch(1)
    for widget in right:
        layout.addWidget(widget)
    return bar
