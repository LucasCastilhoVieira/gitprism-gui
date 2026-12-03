"""What each tool is for: grouping, descriptions and search.

One table feeds the grouped Tools menu, the Tools window and the command
palette, so a tool is described once. Shortcuts stay in `shortcuts.py`.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

from PySide6.QtGui import QAction

from gitprism.gui import shortcuts

GENERAL_GROUP = "Geral"
GROUP_BRING = "Trazer commits"
GROUP_REWRITE = "Reescrever histórico"
GROUP_INVESTIGATE = "Investigar"
GROUP_BRANCHES = "Branches, stash e limpeza"
GROUP_SETUP = "Conflitos e configuração"
TOOL_GROUPS = (GROUP_BRING, GROUP_REWRITE, GROUP_INVESTIGATE, GROUP_BRANCHES, GROUP_SETUP)


@dataclass(frozen=True)
class ToolInfo:
    """Static description of an action. `id` is the shortcut id of the action."""

    id: str
    group: str
    icon: str
    title: str
    short: str  # one line, shown next to the name in the menu
    description: str  # a sentence for the cards of the Tools window
    keywords: tuple[str, ...] = ()

    @property
    def keys(self) -> str:
        item = shortcuts.get(self.id)
        return item.keys[0] if item.keys else ""


def _t(
    id_: str,
    group: str,
    icon: str,
    title: str,
    short: str,
    description: str,
    *keywords: str,
) -> ToolInfo:
    return ToolInfo(id_, group, icon, title, short, description, keywords)


TOOLS: tuple[ToolInfo, ...] = (
    _t(
        "cherry_pick",
        GROUP_BRING,
        "🍒",
        "Cherry-pick",
        "levar commits de outra branch",
        "Copia um commit ou um intervalo de outra branch para a branch de destino.",
        "copiar",
        "pegar commit",
        "aplicar",
    ),
    _t(
        "merge",
        GROUP_BRING,
        "⑂",
        "Merge com prévia",
        "juntar outra branch, vendo os conflitos antes",
        "Mostra o que muda e onde haverá conflito antes de mesclar uma branch na atual.",
        "mesclar",
        "juntar",
        "integrar",
    ),
    _t(
        "rebase",
        GROUP_REWRITE,
        "⇅",
        "Rebase interativo",
        "reordenar, juntar, editar e descartar commits locais",
        "Reorganiza os commits que ainda não foram enviados: ordem, mensagens, squash e descarte.",
        "squash",
        "fixup",
        "reordenar",
        "limpar histórico",
        "reescrever",
    ),
    _t(
        "amend_commit",
        GROUP_REWRITE,
        "✎",
        "Corrigir último commit",
        "mudar a mensagem ou incluir arquivos esquecidos",
        "Troca a mensagem do último commit e inclui os arquivos em stage (se não foi enviado).",
        "amend",
        "mensagem",
        "esqueci arquivo",
        "editar commit",
    ),
    _t(
        "undo_commit",
        GROUP_REWRITE,
        "↶",
        "Desfazer último commit",
        "o commit sai, as alterações ficam em stage",
        "Tira o último commit da branch e devolve as alterações dele para o stage.",
        "reset",
        "voltar",
        "desfazer",
        "uncommit",
    ),
    _t(
        "bisect",
        GROUP_INVESTIGATE,
        "🔍",
        "Bisect guiado",
        "achar o commit que introduziu um bug",
        "Você diz onde o bug existe e onde não existia; o gitprism leva você até o commit culpado.",
        "bug",
        "erro",
        "regressão",
        "quebrou",
        "culpado",
        "busca binária",
    ),
    _t(
        "compare",
        GROUP_INVESTIGATE,
        "⇄",
        "Comparar referências",
        "diferença entre duas branches, tags ou commits",
        "Lista os arquivos e os commits que diferem entre dois lados, sem alterar nada.",
        "diff",
        "comparar branches",
        "diferença",
    ),
    _t(
        "reflog",
        GROUP_INVESTIGATE,
        "⟲",
        "Reflog",
        "onde o HEAD já esteve; recupera commits que sumiram",
        "Diário local de onde o HEAD passou. Serve para voltar a um estado ou achar commits.",
        "recuperar",
        "perdi commit",
        "sumiu",
        "desfazer",
        "histórico do head",
    ),
    _t(
        "branches",
        GROUP_BRANCHES,
        "⎇",
        "Gerenciar branches",
        "trocar, renomear, apagar e criar a partir de remota",
        "Lista branches locais e remotas: trocar, renomear, apagar e criar a partir de remota.",
        "trocar branch",
        "apagar branch",
        "renomear",
        "checkout",
    ),
    _t(
        "fetch",
        GROUP_BRANCHES,
        "⟳",
        "Fetch",
        "atualizar as referências de todos os remotes",
        "Busca as novidades dos remotes e diz quantos commits você está à frente ou atrás.",
        "buscar",
        "baixar",
        "remoto",
    ),
    _t(
        "stash",
        GROUP_BRANCHES,
        "⇩",
        "Stash",
        "guardar alterações e recuperar depois",
        "Guarda as alterações atuais para você trocar de assunto, e devolve quando quiser.",
        "guardar",
        "esconder",
        "pilha",
        "temporário",
    ),
    _t(
        "clean_untracked",
        GROUP_BRANCHES,
        "🧹",
        "Limpar não rastreados",
        "mandar arquivos fora do git para a lixeira",
        "Mostra os arquivos novos que o git não conhece e manda os marcados para a lixeira.",
        "limpar",
        "apagar",
        "untracked",
        "lixo",
        "clean",
    ),
    _t(
        "conflicts",
        GROUP_SETUP,
        "⚔",
        "Resolver conflitos",
        "escolher, bloco a bloco, qual versão fica",
        "Mostra a versão atual e a recebida lado a lado e grava a resolução do arquivo.",
        "merge conflict",
        "conflito",
        "resolver",
    ),
    _t(
        "identity",
        GROUP_SETUP,
        "👤",
        "Usuário do git",
        "nome e e-mail dos seus commits neste repositório",
        "Define quem aparece como autor dos próximos commits só neste repositório.",
        "autor",
        "nome",
        "email",
        "e-mail",
        "user.name",
        "config",
    ),
)

GENERAL: tuple[ToolInfo, ...] = (
    _t("refresh", GENERAL_GROUP, "↻", "Atualizar", "recarregar tudo", "Recarrega a janela."),
    _t(
        "pull", GENERAL_GROUP, "↓", "Pull", "trazer commits (--ff-only)", "Baixa e avança a branch."
    ),
    _t(
        "push",
        GENERAL_GROUP,
        "↑",
        "Push",
        "enviar commits",
        "Envia os commits ao remote.",
        "enviar",
    ),
    _t(
        "new_branch",
        GENERAL_GROUP,
        "+",
        "Nova branch",
        "criar e trocar",
        "Cria uma branch.",
        "criar branch",
    ),
    _t(
        "open_repo",
        GENERAL_GROUP,
        "▤",
        "Abrir repositório",
        "trocar de repositório",
        "Abre outro repositório nesta janela.",
        "pasta",
        "projeto",
    ),
    _t(
        "changes_tab",
        GENERAL_GROUP,
        "①",
        "Aba Alterações",
        "arquivos, stage e commit",
        "",
        "commit",
    ),
    _t("history_tab", GENERAL_GROUP, "②", "Aba Histórico", "commits e diffs", ""),
    _t("issues_tab", GENERAL_GROUP, "③", "Aba Issues", "issues do GitHub/GitLab", ""),
    _t("repos_tab", GENERAL_GROUP, "④", "Aba Repositórios", "repositórios recentes", ""),
    _t("graph_tab", GENERAL_GROUP, "⑤", "Aba Gráfico", "commits em linhas de branches", ""),
    _t("help", GENERAL_GROUP, "?", "Atalhos", "ajuda e lista de atalhos", "", "ajuda", "teclas"),
)


@dataclass
class ToolEntry:
    """A described action bound to its `QAction`."""

    info: ToolInfo
    action: QAction

    @property
    def enabled(self) -> bool:
        return self.action.isEnabled()

    @property
    def reason(self) -> str:
        """Why the action is disabled (its tooltip carries the reason); empty when enabled."""
        if self.action.isEnabled():
            return ""
        return self.action.toolTip() or "Indisponível agora"


def normalize(text: str) -> str:
    """Lowercase without accents, so `reescrever` finds `Reescrever`."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _is_subsequence(needle: str, haystack: str) -> bool:
    chars = iter(haystack)
    return all(ch in chars for ch in needle)


def score(info: ToolInfo, query: str) -> int | None:
    """Lower is better; None = no match. Every word of the query has to match."""
    words = normalize(query).split()
    if not words:
        return 0
    title = normalize(info.title)
    keywords = " ".join(normalize(k) for k in info.keywords)
    rest = normalize(f"{info.short} {info.description} {info.group}")
    total = 0
    for word in words:
        if title.startswith(word) or f" {word}" in title:
            total += 0
        elif word in title:
            total += 1
        elif word in keywords:
            total += 2
        elif word in rest:
            total += 3
        elif len(word) >= 3 and _is_subsequence(word, title):
            total += 5
        else:
            return None
    return total


def search(entries: list[ToolEntry], query: str) -> list[ToolEntry]:
    """Entries matching `query`, best first (the original order breaks ties)."""
    ranked = [(score(e.info, query), i, e) for i, e in enumerate(entries)]
    found = [(s, i, e) for s, i, e in ranked if s is not None]
    found.sort(key=lambda item: (item[0], item[1]))
    return [e for _s, _i, e in found]
