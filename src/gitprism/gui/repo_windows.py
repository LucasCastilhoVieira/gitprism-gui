"""Recent repositories and switching the window to another repository."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QSettings
from PySide6.QtWidgets import QFileDialog, QMenu, QToolButton, QWidget

from gitprism.git.runner import GitRunner, locate_git
from gitprism.git.service import GitService, open_repository
from gitprism.gui import shortcuts
from gitprism.gui.tasks import TaskRunner

MAX_RECENT = 10
SETTINGS_KEY = "repos/recent"
KIND_OPEN = "open_repo"
MSG_CHOOSE = "Escolha a pasta do repositório"
MSG_MISSING = "A pasta não existe mais: {path}"

FolderPicker = Callable[[], str | None]


class RecentRepos:
    """Most recently opened repositories, newest first. Without settings it stays in memory."""

    def __init__(self, settings: QSettings | None = None, limit: int = MAX_RECENT) -> None:
        self._settings = settings
        self._limit = limit
        self._items: list[str] = self._load()

    def _load(self) -> list[str]:
        if self._settings is None:
            return []
        raw = self._settings.value(SETTINGS_KEY, "[]")
        try:
            data = json.loads(raw) if isinstance(raw, str) else []
        except ValueError:
            return []
        if not isinstance(data, list):
            return []
        return [item for item in data if isinstance(item, str) and item][: self._limit]

    def _save(self) -> None:
        if self._settings is not None:
            self._settings.setValue(SETTINGS_KEY, json.dumps(self._items))

    def paths(self) -> list[str]:
        return list(self._items)

    def add(self, path: Path) -> None:
        text = str(path)
        self._items = [text, *(p for p in self._items if p != text)][: self._limit]
        self._save()

    def remove(self, path: str) -> None:
        self._items = [p for p in self._items if p != path]
        self._save()

    def clear(self) -> None:
        self._items = []
        self._save()


def pick_folder(parent: QWidget) -> str | None:
    chosen = QFileDialog.getExistingDirectory(parent, MSG_CHOOSE)
    return chosen or None


def menu_label(path: str) -> str:
    name = Path(path).name or path
    return f"{name}    {path}".replace("&", "&&")


class RepoWindows(QObject):
    """Repositories menu: recent list, switch this window to another repository."""

    def __init__(
        self,
        parent: QWidget,
        *,
        tasks: TaskRunner,
        root: Path,
        recent: RecentRepos,
        find_open: Callable[[Path], QWidget | None],
        open_window: Callable[[GitService], object],
        set_status: Callable[[str], None],
        report: Callable[[str, BaseException], None],
    ) -> None:
        super().__init__(parent)
        self._parent = parent
        self._tasks = tasks
        self._root = root
        self.recent = recent
        self._find_open = find_open
        self._open_window = open_window
        self._set_status = set_status
        self._report = report
        self.pick_folder: FolderPicker = lambda: pick_folder(parent)
        # Called after the list changes (the Repositories tab reloads itself).
        self.changed: Callable[[], None] = lambda: None

        self.action = shortcuts.make_action(parent, "open_repo", "Abrir repositório…", self.choose)
        self.button = QToolButton(parent)
        self.button.setText("▤ Repositórios ▾")
        self.button.setAccessibleName("Repositórios")
        self.button.setToolTip("Repositórios recentes; trocar de repositório nesta janela")
        self.button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu = QMenu(self.button)
        self.menu.setToolTipsVisible(True)
        self.button.setMenu(self.menu)
        self.menu.aboutToShow.connect(self.rebuild_menu)
        self.rebuild_menu()

    def remember(self, root: Path) -> None:
        self.recent.add(root)

    def remove(self, path: str) -> None:
        self.recent.remove(path)
        self.changed()

    def clear(self) -> None:
        self.recent.clear()
        self.changed()

    def rebuild_menu(self) -> None:
        self.menu.clear()
        self.menu.addAction(self.action)
        paths = self.recent.paths()
        if not paths:
            return
        self.menu.addSeparator()
        for path in paths:
            action = self.menu.addAction(menu_label(path))
            action.setToolTip(path)
            action.setData(path)
            if Path(path) == self._root:
                action.setCheckable(True)
                action.setChecked(True)
            action.triggered.connect(lambda _c=False, p=path: self.open_path(p))
        self.menu.addSeparator()
        clear = self.menu.addAction("Limpar a lista")
        clear.triggered.connect(lambda _c=False: self.clear())

    def choose(self) -> None:
        path = self.pick_folder()
        if path:
            self.open_path(path)

    def open_path(self, path: str) -> None:
        """Resolve the repository of `path` (in a thread) and switch this window to it."""
        if not Path(path).is_dir():
            self.recent.remove(path)
            self.changed()
            self._set_status(MSG_MISSING.format(path=path))
            return
        folder = Path(path)

        def load() -> GitService:
            return open_repository(GitRunner(locate_git(), folder))

        self._tasks.read(KIND_OPEN, load, self._opened, self._failed)

    def _opened(self, service: GitService) -> None:
        if self._find_open(service.root) is not None:
            self._set_status(f"{service.root.name} já está aberto")
            return
        self.recent.add(service.root)
        self._open_window(service)

    def _failed(self, exc: Exception) -> None:
        self._report("Não foi possível abrir o repositório", exc)
