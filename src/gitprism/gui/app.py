"""Qt application startup."""

from __future__ import annotations

import os
import signal
import sys
from types import FrameType, TracebackType

from PySide6.QtCore import QCoreApplication, QSettings, QTimer
from PySide6.QtWidgets import QApplication

from gitprism.git.service import GitService
from gitprism.gui.appearance import appearance
from gitprism.gui.main_window import MainWindow
from gitprism.gui.repo_windows import RecentRepos

SIGINT_POLL_MS = 200


def _install_excepthook(window: MainWindow) -> None:
    def hook(exc_type: type[BaseException], exc: BaseException, tb: TracebackType | None) -> None:
        exc.__traceback__ = tb
        # After a repository switch the window shown is a new one.
        (MainWindow.current() or window).report_unexpected(exc)

    sys.excepthook = hook


def run_gui(service: GitService) -> int:
    """Open the window and run the event loop. Returns the exit code."""
    # Without the GTK theme, Qt prints no warnings of its own and does not abort.
    os.environ.setdefault("QT_QPA_PLATFORMTHEME", "")
    existing = QCoreApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("gitprism")
    # Theme is read before the window is created, to avoid flashing the wrong colors.
    settings = QSettings("gitprism", "gitprism")
    appearance().start(settings)
    window = MainWindow(service, auto_refresh=True, recent=RecentRepos(settings))
    previous_hook = sys.excepthook
    _install_excepthook(window)

    def on_sigint(_signum: int, _frame: FrameType | None) -> None:
        app.closeAllWindows()

    previous_sigint = signal.signal(signal.SIGINT, on_sigint)
    # The Qt loop does not return control to Python; an idle timer lets SIGINT be handled.
    ticker = QTimer(window)
    ticker.start(SIGINT_POLL_MS)
    ticker.timeout.connect(lambda: None)

    window.show()
    QTimer.singleShot(0, window.refresh)
    try:
        return int(app.exec())
    finally:
        sys.excepthook = previous_hook
        signal.signal(signal.SIGINT, previous_sigint)
