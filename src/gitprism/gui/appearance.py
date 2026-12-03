"""Appearance: picks the theme (System, Light, Dark), applies palette and stylesheet.

A single object (`appearance()`) holds the current theme and notifies widgets
through the `changed` signal so they repaint diffs and status colors.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, QSettings, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory

from gitprism.gui.theme import DARK, LIGHT, Theme

MODES = ("system", "light", "dark")
MODE_LABELS = {"system": "Seguir o sistema", "light": "Claro", "dark": "Escuro"}
MODE_SHORT = {"system": "Sistema", "light": "Claro", "dark": "Escuro"}
SETTINGS_KEY = "appearance/theme"
MONO_FAMILIES = ("Cascadia Mono", "JetBrains Mono", "DejaVu Sans Mono", "Menlo", "Consolas")
MONO_POINT_SIZE = 10


def monospace_font() -> QFont:
    """First available monospace font from the list, else the system fixed font."""
    available = set(QFontDatabase.families())
    for family in MONO_FAMILIES:
        if family in available:
            font = QFont(family)
            break
    else:
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPointSize(MONO_POINT_SIZE)
    return font


def build_palette(theme: Theme) -> QPalette:
    palette = QPalette()
    roles = QPalette.ColorRole
    pairs = {
        roles.Window: theme.window,
        roles.WindowText: theme.text,
        roles.Base: theme.panel,
        roles.AlternateBase: theme.panel_alt,
        roles.Text: theme.text,
        roles.Button: theme.secondary_bg,
        roles.ButtonText: theme.secondary_fg,
        roles.BrightText: theme.error,
        roles.Highlight: theme.selection_bg,
        roles.HighlightedText: theme.selection_fg,
        roles.ToolTipBase: theme.tooltip_bg,
        roles.ToolTipText: theme.tooltip_fg,
        roles.PlaceholderText: theme.text_secondary,
        roles.Link: theme.focus,
        roles.Mid: theme.border,
        roles.Midlight: theme.panel_alt,
        roles.Dark: theme.border,
        roles.Light: theme.panel,
        roles.Shadow: theme.border,
    }
    for role, color in pairs.items():
        palette.setColor(role, QColor(color))
    disabled = QPalette.ColorGroup.Disabled
    for role in (roles.Text, roles.ButtonText, roles.WindowText):
        palette.setColor(disabled, role, QColor(theme.secondary_disabled_fg))
    inactive = QPalette.ColorGroup.Inactive
    palette.setColor(inactive, roles.Highlight, QColor(theme.selection_inactive_bg))
    palette.setColor(inactive, roles.HighlightedText, QColor(theme.selection_inactive_fg))
    return palette


def build_stylesheet(t: Theme) -> str:
    """Stylesheet generated from the tokens; no hard-coded color outside `theme.py`."""
    return f"""
QToolTip {{ color: {t.tooltip_fg}; background: {t.tooltip_bg}; border: 1px solid {t.border};
    padding: 4px; }}
QPushButton, QToolButton {{ background: {t.secondary_bg}; color: {t.secondary_fg};
    border: 1px solid {t.secondary_border}; border-radius: 4px; padding: 4px 10px;
    min-height: 18px; }}
QToolButton {{ padding: 3px 7px; }}
QToolButton::menu-indicator {{ image: none; width: 0px; }}
QPushButton:hover, QToolButton:hover {{ background: {t.secondary_hover}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {t.selection_inactive_bg}; }}
QPushButton:focus, QToolButton:focus {{ border: 1px solid {t.focus}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {t.secondary_disabled_fg}; }}
QToolButton:checked {{ background: {t.selection_inactive_bg}; border: 1px solid {t.focus}; }}
QPushButton[variant="primary"], QToolButton[variant="primary"] {{ background: {t.primary_bg};
    color: {t.primary_fg}; border: 1px solid {t.primary_bg}; font-weight: 600; }}
QPushButton[variant="primary"]:hover, QToolButton[variant="primary"]:hover {{
    background: {t.primary_hover}; }}
QPushButton[variant="primary"]:disabled, QToolButton[variant="primary"]:disabled {{
    background: {t.primary_disabled_bg}; color: {t.primary_disabled_fg};
    border-color: {t.primary_disabled_bg}; }}
QPushButton[variant="danger"], QToolButton[variant="danger"] {{ background: {t.danger_bg};
    color: {t.danger_fg}; border: 1px solid {t.danger_bg}; }}
QPushButton[variant="danger"]:hover, QToolButton[variant="danger"]:hover {{
    background: {t.danger_hover}; }}
QPushButton[variant="danger"]:disabled, QToolButton[variant="danger"]:disabled {{
    background: {t.danger_disabled_bg}; color: {t.danger_disabled_fg};
    border-color: {t.danger_disabled_bg}; }}
QToolBar {{ background: {t.panel_alt}; border: none; border-bottom: 1px solid {t.border};
    spacing: 4px; padding: 4px; }}
QToolBar QToolButton {{ background: transparent; border: 1px solid transparent; }}
QToolBar QToolButton:hover {{ background: {t.secondary_hover};
    border: 1px solid {t.secondary_border}; }}
QToolBar QToolButton:disabled {{ color: {t.secondary_disabled_fg}; }}
QWidget#ActionBar {{ background: {t.panel_alt}; border: 1px solid {t.border}; }}
QWidget#ActionBar QToolButton {{ padding: 2px 7px; }}
QTabWidget::pane {{ border: 1px solid {t.border}; top: -1px; background: {t.window}; }}
QTabBar::tab {{ background: {t.panel_alt}; color: {t.text_secondary}; padding: 6px 16px;
    border: 1px solid {t.border}; border-bottom: none; margin-right: 2px;
    border-top-left-radius: 4px; border-top-right-radius: 4px; }}
QTabBar::tab:selected {{ background: {t.panel}; color: {t.text};
    border-top: 2px solid {t.focus}; }}
QTabBar::tab:hover:!selected {{ color: {t.text}; }}
QHeaderView::section {{ background: {t.panel_alt}; color: {t.text}; border: none;
    border-right: 1px solid {t.border}; border-bottom: 1px solid {t.border};
    padding: 4px 6px; font-weight: 600; }}
QTreeView, QTableView, QListView, QPlainTextEdit, QTextEdit, QLineEdit {{
    background: {t.panel}; color: {t.text}; border: 1px solid {t.border};
    selection-background-color: {t.selection_bg}; selection-color: {t.selection_fg}; }}
QTreeView::item, QTableView::item {{ padding: 2px 0px; }}
QLineEdit {{ padding: 4px 6px; border-radius: 3px; }}
QTreeView:focus, QTableView:focus, QPlainTextEdit:focus, QTextEdit:focus, QLineEdit:focus {{
    border: 1px solid {t.focus}; }}
QComboBox {{ padding: 3px 8px; }}
QSplitter::handle {{ background: {t.window}; }}
QSplitter::handle:hover {{ background: {t.focus}; }}
QStatusBar {{ background: {t.panel_alt}; color: {t.text}; border-top: 1px solid {t.border}; }}
QStatusBar QLabel {{ padding: 0px 4px; }}
QLabel[role="secondary"] {{ color: {t.text_secondary}; }}
QLabel[role="banner"] {{ color: {t.warning}; background: {t.panel_alt};
    border: 1px solid {t.border}; padding: 3px 6px; }}
QLabel[role="error"] {{ color: {t.error}; }}
QMenu {{ background: {t.panel}; color: {t.text}; border: 1px solid {t.border}; }}
QMenu::item {{ padding: 5px 22px 5px 22px; }}
QMenu::item:selected {{ background: {t.selection_bg}; color: {t.selection_fg}; }}
QMenu::item:disabled {{ color: {t.secondary_disabled_fg}; }}
"""


class Appearance(QObject):
    """Current theme and chosen mode (`system`, `light`, `dark`)."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._mode = "system"
        self._theme = LIGHT
        self._settings: QSettings | None = None
        self._fallback_dark: bool | None = None
        self._watching = False

    @property
    def theme(self) -> Theme:
        return self._theme

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def started(self) -> bool:
        return self._watching

    def start(self, settings: QSettings | None = None) -> None:
        """Read the saved mode (if `settings` is given), apply it and start following the system."""
        self._settings = settings
        if settings is not None:
            saved = settings.value(SETTINGS_KEY, "system")
            self._mode = saved if isinstance(saved, str) and saved in MODES else "system"
        if self._fallback_dark is None:
            lightness = QGuiApplication.palette().color(QPalette.ColorRole.Window).lightness()
            self._fallback_dark = lightness < 128
        if not self._watching:
            QGuiApplication.styleHints().colorSchemeChanged.connect(self._on_system_changed)
            self._watching = True
        self._apply()

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"invalid theme mode: {mode}")
        self._mode = mode
        if self._settings is not None:
            self._settings.setValue(SETTINGS_KEY, mode)
        self._apply()

    def system_is_dark(self) -> bool:
        scheme = QGuiApplication.styleHints().colorScheme()
        if scheme == Qt.ColorScheme.Dark:
            return True
        if scheme == Qt.ColorScheme.Light:
            return False
        return bool(self._fallback_dark)

    def resolve(self) -> Theme:
        if self._mode == "dark":
            return DARK
        if self._mode == "light":
            return LIGHT
        return DARK if self.system_is_dark() else LIGHT

    def _on_system_changed(self, _scheme: Qt.ColorScheme) -> None:
        if self._mode == "system":
            self._apply()

    def _apply(self) -> None:
        self._theme = self.resolve()
        app = QApplication.instance()
        if isinstance(app, QApplication):
            fusion = QStyleFactory.create("Fusion")
            if fusion is not None and app.style().name().lower() != "fusion":
                app.setStyle(fusion)
            app.setPalette(build_palette(self._theme))
            app.setStyleSheet(build_stylesheet(self._theme))
        self.changed.emit()


_instance: Appearance | None = None


def appearance() -> Appearance:
    """Single appearance object of the application."""
    global _instance
    if _instance is None:
        _instance = Appearance()
    return _instance


def current_theme() -> Theme:
    return appearance().theme
