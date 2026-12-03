"""Conflict resolver wiring: the action, the dialog and the git writes."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QWidget

from gitprism.git.conflicts import Choice, ConflictFile, ConflictService
from gitprism.git.errors import GitPrismError
from gitprism.git.models import StatusSnapshot
from gitprism.gui import shortcuts
from gitprism.gui.conflict_dialog import MSG_NO_CONFLICTS, ConflictDialog
from gitprism.gui.state import error_text
from gitprism.gui.tasks import TaskRunner

Writer = Callable[..., bool]
Confirmer = Callable[[str, str, str], bool]
StatusSetter = Callable[[str], None]

TIP_NONE = "Nenhum arquivo em conflito"
TIP_BUSY = "Aguarde a operação atual terminar"
MSG_ALL_DONE = "Todos os conflitos resolvidos. Clique em Continuar na faixa do topo, se houver."


class ConflictController(QObject):
    """Opens the resolver and applies the choices through the serialized writer."""

    def __init__(
        self,
        parent: QWidget,
        *,
        service: ConflictService,
        tasks: TaskRunner,
        write: Writer,
        confirm: Confirmer,
        set_status: StatusSetter,
        report: Callable[[str, BaseException], None],
        snapshot: Callable[[], StatusSnapshot | None],
    ) -> None:
        super().__init__(parent)
        self._parent = parent
        self._service = service
        self._tasks = tasks
        self._write = write
        self._confirm = confirm
        self._set_status = set_status
        self._report = report
        self._snapshot = snapshot
        self._current: ConflictFile | None = None
        self.dialog: ConflictDialog | None = None
        self.action = shortcuts.make_action(parent, "conflicts", "Resolver conflitos…", self.open)
        self.update_state()

    def conflict_count(self) -> int:
        snapshot = self._snapshot()
        return len(snapshot.conflicts) if snapshot is not None else 0

    def update_state(self) -> None:
        busy = self._tasks.write_busy
        count = self.conflict_count()
        self.action.setEnabled(count > 0 and not busy)
        reason = TIP_NONE if not count else TIP_BUSY if busy else None
        self.action.setToolTip(
            shortcuts.tooltip("conflicts", reason) if reason else shortcuts.tooltip("conflicts")
        )
        if self.dialog is not None:
            self.dialog.set_busy(busy)

    def open(self) -> ConflictDialog | None:
        if not self.action.isEnabled():
            return None
        if self.dialog is None:
            dialog = ConflictDialog(self._parent)
            dialog.file_selected.connect(self._load_file)
            dialog.save_requested.connect(self._save)
            dialog.ours_requested.connect(lambda: self._whole_file(theirs=False))
            dialog.theirs_requested.connect(lambda: self._whole_file(theirs=True))
            dialog.delete_requested.connect(self._delete)
            self.dialog = dialog
        self.dialog.show()
        self.dialog.raise_()
        self._reload_list()
        return self.dialog

    def _reload_list(self) -> None:
        def show(paths: list[str]) -> None:
            dialog = self.dialog
            if dialog is None:
                return
            if not paths and dialog.isVisible():
                dialog.set_paths([])
                dialog.title.setText(MSG_NO_CONFLICTS)
                self._set_status(MSG_ALL_DONE)
                dialog.close()
                return
            dialog.set_paths(paths)

        self._tasks.read(
            "conflict_list",
            self._service.unmerged_paths,
            show,
            lambda exc: self._report("Falha ao listar os conflitos", exc),
        )

    def _load_file(self, path: str) -> None:
        self._current = None

        def show(conflict: ConflictFile) -> None:
            if self.dialog is not None and self.dialog.selected_path() == path:
                self._current = conflict
                self.dialog.show_conflict(conflict)

        def failed(exc: Exception) -> None:
            if self.dialog is not None and self.dialog.selected_path() == path:
                text = exc.message if isinstance(exc, GitPrismError) else error_text(exc)
                self.dialog.show_message(f"{path}: {text}")

        self._tasks.read("conflict_file", lambda: self._service.load(path), show, failed)

    def _done(self, message: str) -> Callable[[object], None]:
        def done(_value: object) -> None:
            self._set_status(message)
            self._reload_list()

        return done

    def _save(self, texts: list[str]) -> None:
        conflict = self._current
        if conflict is None or self._tasks.write_busy:
            return
        choices: list[Choice | str] = list(texts)
        self._write(
            "resolver conflito",
            lambda: self._service.resolve(conflict, choices),
            self._done(f"{conflict.path} resolvido e marcado (git add)"),
            label="resolver conflito",
        )

    def _whole_file(self, *, theirs: bool) -> None:
        dialog = self.dialog
        path = dialog.selected_path() if dialog is not None else None
        if path is None or self._tasks.write_busy:
            return
        side = "recebida" if theirs else "atual"
        question = (
            f"Usar a versão {side} de {path} inteira? Os outros blocos do arquivo também "
            "ficam com essa versão."
        )
        if not self._confirm(question, "Usar", "Cancelar"):
            return
        self._write(
            "resolver conflito",
            lambda: self._service.take_side(path, theirs=theirs),
            self._done(f"{path}: versão {side} aplicada"),
            label="resolver conflito",
        )

    def _delete(self) -> None:
        dialog = self.dialog
        path = dialog.selected_path() if dialog is not None else None
        if path is None or self._tasks.write_busy:
            return
        question = f"Excluir {path} do repositório e do disco (git rm)?"
        if not self._confirm(question, "Excluir", "Cancelar"):
            return
        self._write(
            "excluir arquivo",
            lambda: self._service.delete(path),
            self._done(f"{path} excluído"),
            label="excluir arquivo",
        )
