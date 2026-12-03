"""Single source of keyboard shortcuts.

The same table feeds the window's `QAction`s, the button tooltips and the help
text (F1). Shortcuts handled directly by widgets (Space, Esc, Enter…) appear
in the table with `registered=False`; entries with `reserved=True` hold the key
but create no action and are left out of the help.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QWidget

from gitprism.gui.action_bars import label_action


class Context(Enum):
    """Where the shortcut applies. `GENERAL` applies on every tab."""

    GENERAL = "Geral"
    CHANGES = "Alterações"
    HISTORY = "Histórico"
    DIFF = "Diff"


GENERAL = Context.GENERAL
CHANGES = Context.CHANGES
HISTORY = Context.HISTORY
DIFF = Context.DIFF
HELP_CONTEXT_ORDER = (GENERAL, CHANGES, HISTORY, DIFF)


@dataclass(frozen=True)
class Shortcut:
    """An action with its shortcuts.

    `keys` are the sequences registered on the `QAction`; `extra_keys` are keys
    handled by widgets and only documented. `tip` is the base tooltip text.
    """

    id: str
    contexts: tuple[Context, ...]
    keys: tuple[str, ...]
    description: str
    tip: str
    extra_keys: tuple[str, ...] = ()
    registered: bool = True
    reserved: bool = False

    @property
    def all_keys(self) -> tuple[str, ...]:
        return self.keys + self.extra_keys


def _s(
    id_: str,
    contexts: tuple[Context, ...],
    keys: tuple[str, ...],
    description: str,
    tip: str,
    *,
    extra: tuple[str, ...] = (),
    registered: bool = True,
    reserved: bool = False,
) -> Shortcut:
    return Shortcut(id_, contexts, keys, description, tip, extra, registered, reserved)


SHORTCUTS: tuple[Shortcut, ...] = (
    _s("refresh", (GENERAL,), ("F5", "Ctrl+R"), "Atualizar", "Atualizar"),
    _s("changes_tab", (GENERAL,), ("Ctrl+1",), "Aba Alterações", "Aba Alterações"),
    _s("history_tab", (GENERAL,), ("Ctrl+2",), "Aba Histórico", "Aba Histórico"),
    _s("issues_tab", (GENERAL,), ("Ctrl+3",), "Aba Issues", "Aba Issues"),
    _s("repos_tab", (GENERAL,), ("Ctrl+4",), "Aba Repositórios", "Aba Repositórios"),
    _s("graph_tab", (GENERAL,), ("Ctrl+5",), "Aba Gráfico", "Aba Gráfico"),
    _s("next_tab", (GENERAL,), ("Ctrl+Tab",), "Próxima aba", "Próxima aba"),
    _s("previous_tab", (GENERAL,), ("Ctrl+Shift+Tab",), "Aba anterior", "Aba anterior"),
    _s("branch_menu", (GENERAL,), ("Ctrl+B",), "Menu de branches", "Trocar de branch"),
    _s("new_branch", (GENERAL,), ("Ctrl+Shift+N",), "Nova branch…", "Criar nova branch"),
    _s("pull", (GENERAL,), ("Ctrl+Shift+L",), "Pull (--ff-only)", "Pull --ff-only"),
    _s("push", (GENERAL,), ("Ctrl+Shift+P",), "Push", "Push"),
    _s(
        "find",
        (GENERAL,),
        ("Ctrl+F",),
        "Buscar arquivos (Alterações) / buscar commits (Histórico)",
        "Buscar",
    ),
    _s(
        "open_folder",
        (GENERAL,),
        ("Ctrl+Shift+O",),
        "Abrir a pasta do repositório",
        "Abrir a pasta do repositório",
    ),
    _s("help", (GENERAL,), ("F1",), "Esta ajuda", "Ajuda"),
    _s("quit", (GENERAL,), ("Ctrl+Q", "Ctrl+W"), "Sair", "Sair"),
    _s(
        "copy_text",
        (GENERAL,),
        (),
        "Copiar texto selecionado",
        "Copiar texto selecionado",
        extra=("Ctrl+C",),
        registered=False,
    ),
    _s(
        "merge",
        (GENERAL,),
        ("Ctrl+Shift+M",),
        "Merge com prévia de conflitos e escolha de arquivos",
        "Merge com prévia",
    ),
    _s("fetch", (GENERAL,), ("Ctrl+Shift+G",), "Fetch de todos os remotes", "Fetch"),
    _s(
        "branches",
        (GENERAL,),
        ("Ctrl+Shift+B",),
        "Gerenciar branches (renomear, apagar, remotas)",
        "Gerenciar branches",
    ),
    _s(
        "stash",
        (GENERAL,),
        ("Ctrl+Shift+S",),
        "Stash: guardar e recuperar alterações",
        "Stash",
    ),
    _s(
        "cherry_pick",
        (GENERAL,),
        ("Ctrl+Shift+K",),
        "Cherry-pick de um commit ou intervalo para outra branch",
        "Cherry-pick",
    ),
    _s(
        "undo_commit",
        (GENERAL,),
        ("Ctrl+Alt+Z",),
        "Desfazer o último commit (as alterações ficam em stage)",
        "Desfazer último commit",
    ),
    _s(
        "amend_commit",
        (GENERAL,),
        ("Ctrl+Alt+E",),
        "Corrigir o último commit (mensagem e arquivos em stage), se ainda não foi enviado",
        "Corrigir último commit",
    ),
    _s(
        "tools_window",
        (GENERAL,),
        ("Ctrl+Shift+T",),
        "Janela de ferramentas: todas as ferramentas, agrupadas e com explicação",
        "Todas as ferramentas",
    ),
    _s(
        "command_palette",
        (GENERAL,),
        ("Ctrl+K",),
        "Buscar uma ação pelo nome ou pelo que ela faz",
        "Buscar ação",
    ),
    _s(
        "rebase",
        (GENERAL,),
        ("Ctrl+Alt+R",),
        "Rebase interativo dos commits locais: reordenar, juntar, editar e descartar",
        "Rebase interativo",
    ),
    _s(
        "bisect",
        (GENERAL,),
        ("Ctrl+Alt+G",),
        "Bisect guiado: achar o commit que introduziu um bug",
        "Bisect guiado",
    ),
    _s(
        "identity",
        (GENERAL,),
        ("Ctrl+Alt+U",),
        "Usuário do git (nome e e-mail) deste repositório",
        "Usuário do git",
    ),
    _s(
        "reflog",
        (GENERAL,),
        ("Ctrl+Shift+R",),
        "Reflog: onde o HEAD já esteve, para voltar a um estado",
        "Reflog",
    ),
    _s(
        "compare",
        (GENERAL,),
        ("Ctrl+Shift+D",),
        "Comparar duas branches, tags ou commits",
        "Comparar referências",
    ),
    _s(
        "conflicts",
        (GENERAL,),
        ("Ctrl+Shift+E",),
        "Resolver conflitos de merge dentro do gitprism",
        "Resolver conflitos",
    ),
    _s(
        "open_repo",
        (GENERAL,),
        ("Ctrl+Alt+O",),
        "Abrir outro repositório (troca nesta mesma janela)",
        "Abrir repositório",
    ),
    _s(
        "blame",
        (CHANGES, HISTORY),
        ("Ctrl+Alt+B",),
        "Blame: autor de cada linha do arquivo selecionado",
        "Blame",
    ),
    _s(
        "file_version",
        (HISTORY,),
        ("Ctrl+Alt+V",),
        "Ver o arquivo selecionado na versão do commit e restaurá-la",
        "Ver arquivo nesta versão",
    ),
    _s(
        "toggle_stage",
        (CHANGES,),
        (),
        "Stage/Unstage do arquivo selecionado",
        "Stage/Unstage do arquivo selecionado",
        extra=("Space", "Enter"),
        registered=False,
    ),
    _s("stage_all", (CHANGES,), ("Ctrl+Shift+A",), "Stage tudo", "Stage tudo"),
    _s("unstage_all", (CHANGES,), ("Ctrl+Shift+U",), "Unstage tudo", "Unstage tudo"),
    _s("commit", (CHANGES,), ("Ctrl+Enter", "Ctrl+Return"), "Commit", "Criar commit"),
    _s(
        "focus_message",
        (CHANGES,),
        ("Ctrl+L",),
        "Foco na mensagem de commit",
        "Foco na mensagem de commit",
    ),
    _s(
        "commit_push",
        (CHANGES,),
        ("Ctrl+Shift+Return", "Ctrl+Shift+Enter"),
        "Commit e push em seguida",
        "Commit e push",
    ),
    _s(
        "stage_hunk",
        (CHANGES,),
        ("Ctrl+Alt+H",),
        "Stage (ou unstage) do trecho do diff sob o cursor",
        "Stage do trecho",
    ),
    _s(
        "stage_lines",
        (CHANGES,),
        ("Ctrl+Alt+J",),
        "Stage (ou unstage) das linhas selecionadas no diff",
        "Stage das linhas",
    ),
    _s(
        "clean_untracked",
        (CHANGES,),
        ("Ctrl+Alt+X",),
        "Limpar arquivos não rastreados (vão para a lixeira)",
        "Limpar não rastreados",
    ),
    _s(
        "discard",
        (CHANGES,),
        ("Ctrl+Shift+Delete",),
        "Descartar alterações do arquivo selecionado",
        "Descartar alterações do arquivo selecionado",
    ),
    _s(
        "open_file",
        (CHANGES,),
        ("Ctrl+O",),
        "Abrir o arquivo selecionado no aplicativo padrão",
        "Abrir o arquivo no aplicativo padrão",
    ),
    _s(
        "edit_file",
        (CHANGES,),
        ("Ctrl+E",),
        "Editar o arquivo selecionado aqui mesmo (de novo: voltar ao diff)",
        "Editar o arquivo",
    ),
    _s(
        "save_file",
        (CHANGES,),
        ("Ctrl+S",),
        "Salvar o arquivo em edição",
        "Salvar o arquivo",
    ),
    _s(
        "copy_path",
        (CHANGES, HISTORY),
        ("Ctrl+Alt+C",),
        "Copiar o caminho do arquivo selecionado",
        "Copiar o caminho do arquivo",
    ),
    _s(
        "next_file",
        (CHANGES, HISTORY),
        ("Alt+Down",),
        "Próximo arquivo da lista",
        "Próximo arquivo",
    ),
    _s(
        "previous_file",
        (CHANGES, HISTORY),
        ("Alt+Up",),
        "Arquivo anterior da lista",
        "Arquivo anterior",
    ),
    _s(
        "copy_hash",
        (HISTORY,),
        ("Ctrl+Shift+C",),
        "Copiar o hash completo do commit selecionado",
        "Copiar hash",
    ),
    _s(
        "copy_short_hash",
        (HISTORY,),
        (),
        "Copiar o hash curto (menu de contexto)",
        "Copiar hash curto",
        registered=False,
    ),
    _s(
        "toggle_all",
        (HISTORY,),
        ("Ctrl+D",),
        "Alternar Todos os arquivos / último arquivo",
        "Todos os arquivos",
    ),
    _s(
        "clear_search",
        (HISTORY,),
        (),
        "Limpar a busca de commits",
        "Limpar a busca",
        extra=("Esc",),
        registered=False,
    ),
    _s(
        "find_in_diff",
        (DIFF,),
        ("Ctrl+Shift+F",),
        "Buscar no diff exibido",
        "Buscar no diff",
    ),
    _s(
        "find_next",
        (DIFF,),
        ("F3",),
        "Próximo resultado da busca",
        "Próximo resultado",
        extra=("Enter",),
    ),
    _s(
        "find_previous",
        (DIFF,),
        ("Shift+F3",),
        "Resultado anterior da busca",
        "Resultado anterior",
        extra=("Shift+Enter",),
    ),
    _s(
        "close_search",
        (DIFF,),
        (),
        "Fechar a barra de busca",
        "Fechar busca",
        extra=("Esc",),
        registered=False,
    ),
)

_BY_ID = {item.id: item for item in SHORTCUTS}


def get(shortcut_id: str) -> Shortcut:
    return _BY_ID[shortcut_id]


def tooltip(shortcut_id: str, text: str | None = None) -> str:
    """Tooltip `Text (Shortcut)`; shows the first registered key and the extra ones."""
    item = get(shortcut_id)
    base = text if text is not None else item.tip
    shown = (item.keys[:1] + item.extra_keys) if item.keys else item.extra_keys
    return f"{base} ({', '.join(shown)})" if shown else base


def make_action(
    parent: QWidget, shortcut_id: str, text: str, slot: Callable[[], object]
) -> QAction:
    """Create the `QAction` with the table's shortcuts and tooltip."""
    item = get(shortcut_id)
    if not item.registered or item.reserved:
        raise ValueError(f"shortcut has no registrable action: {shortcut_id}")
    action = QAction(text, parent)
    if item.keys:
        action.setShortcuts([QKeySequence(key) for key in item.keys])
    action.setToolTip(tooltip(shortcut_id))
    action.triggered.connect(lambda _checked=False: slot())
    return label_action(action, shortcut_id)


def help_text() -> str:
    """`Atalhos` block of the help, grouped by context."""
    lines = ["Atalhos"]
    for context in HELP_CONTEXT_ORDER:
        entries = [s for s in SHORTCUTS if context in s.contexts and not s.reserved]
        lines.append(f"\n{context.value}")
        for item in entries:
            lines.append(f"  {', '.join(item.all_keys):<24}{item.description}")
    return "\n".join(lines)
