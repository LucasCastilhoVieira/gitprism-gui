# gitprism

Interface gráfica desktop (PySide6/Qt 6), no estilo do gitk, para controlar operações do git: arquivos alterados, stage/unstage, commit, branches, histórico, diff colorido, merge, cherry-pick, rebase interativo, bisect, conflitos, issues, push e pull.

## Instalação

Requer Python 3.10+, git 2.23+ e uma sessão gráfica (X11 ou Wayland no Linux).

```bash
pipx install git+https://github.com/LucasCastilhoVieira/gitprism-gui.git
```

Pronto: o comando `gitprism` fica disponível em qualquer terminal, sem ativar ambiente virtual. Para atualizar para a versão mais nova: `pipx upgrade gitprism`. Para remover: `pipx uninstall gitprism`.

Se não tiver o pipx: `sudo apt install pipx && pipx ensurepath` (Debian/Ubuntu), `brew install pipx` (macOS) ou `python3 -m pip install --user pipx` (outros). No Ubuntu 23.04+ e no Debian 12+, `pip install` direto no Python do sistema é bloqueado (`externally-managed-environment`); por isso o pipx.

Para guardar o token das issues no chaveiro do sistema, instale também o `keyring`: `pipx inject gitprism keyring`.

O PySide6 traz o Qt por wheel, sem instalar o Qt separadamente.

**Linux:** o Qt 6.5+ precisa da biblioteca `libxcb-cursor0` e de outras libs xcb para abrir a janela no X11. Se o gitprism acusar a falta delas ou o Qt falhar ao iniciar:

```bash
sudo apt install libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 \
    libxcb-render-util0 libxcb-xinerama0 libxcb-xkb1 libxkbcommon-x11-0
```

Para desenvolvimento:

```bash
git clone https://github.com/LucasCastilhoVieira/gitprism.git && cd gitprism
python3 -m venv .venv && source .venv/bin/activate   # ou: uv venv .venv
pip install -e ".[dev]"
```

## Uso

Dentro de qualquer repositório git:

```bash
gitprism
```

A janela tem a barra de ferramentas (branch, Nova branch, Atualizar, Pull `--ff-only`, Fetch, Push, Repositórios, Ferramentas, Abrir pasta, Tema e Atalhos) e cinco abas: **Alterações** (arquivos agrupados, mensagem de commit e diff), **Histórico** (commits, detalhes e diff do commit, carregados 200 por vez), **Issues** (issues do GitHub ou GitLab do repositório), **Repositórios** (repositórios recentes, para trocar) e **Gráfico** (os commits desenhados como linhas de branches). Toda ação com atalho também tem um botão visível: Abrir, Copiar caminho e Descartar abaixo da lista de arquivos; Anterior, Próximo e Buscar no diff acima do diff; Copiar hash e Hash curto acima dos detalhes do commit; Todos os arquivos na barra do diff do histórico. O botão **? Atalhos** (`F1`) mostra todos os atalhos.

**Tema:** o botão **◐ Tema** escolhe entre Seguir o sistema, Claro e Escuro (cores inspiradas no VS Code Light+ / Dark+). A escolha fica salva entre execuções.

**Diff:** números de linha antigo | novo à esquerda, fundo verde/vermelho por linha, destaque das palavras alteradas entre a linha removida e a adicionada, cabeçalhos de arquivo e de hunk destacados e syntax highlighting pela extensão do arquivo (Pygments). Acima de 5000 linhas o diff aparece sem syntax highlighting, para não travar.

Os atalhos vêm de uma tabela única (`src/gitprism/gui/shortcuts.py`), que também gera os tooltips e a ajuda (`F1`). Os tooltips dos botões mostram o atalho, por exemplo `Push (Ctrl+Shift+P)`.

**Geral**

| Atalho | Ação |
|--------|------|
| `F5` / `Ctrl+R` | atualizar |
| `Ctrl+1` / `Ctrl+2` / `Ctrl+3` / `Ctrl+4` / `Ctrl+5` | aba Alterações / Histórico / Issues / Repositórios / Gráfico |
| `Ctrl+Tab` / `Ctrl+Shift+Tab` | próxima / anterior aba |
| `Ctrl+B` | menu de branches |
| `Ctrl+Shift+N` | nova branch |
| `Ctrl+Shift+L` / `Ctrl+Shift+P` | pull `--ff-only` / push |
| `Ctrl+F` | aba Alterações: filtrar arquivos por nome ou caminho; aba Histórico: busca de commits; aba Issues: filtrar issues; aba Repositórios: buscar repositórios |
| `Ctrl+Shift+O` | abrir a pasta do repositório |
| `Ctrl+K` | buscar uma ação pelo nome ou pelo que ela faz (paleta de comandos) |
| `Ctrl+Shift+T` | janela de ferramentas: todas as ferramentas, agrupadas e com explicação |
| `Ctrl+Alt+O` | abrir outro repositório (troca nesta mesma janela) |
| `Ctrl+C` | copiar texto selecionado |
| `F1` | ajuda |
| `Ctrl+Q` / `Ctrl+W` | sair |

**Alterações**

| Atalho | Ação |
|--------|------|
| `Space` / `Enter` | stage / unstage do arquivo selecionado |
| `Ctrl+Shift+A` / `Ctrl+Shift+U` | stage / unstage de tudo |
| `Ctrl+Enter` / `Ctrl+Return` | commit |
| `Ctrl+Shift+Enter` / `Ctrl+Shift+Return` | commit e push em seguida |
| `Ctrl+L` | foco na mensagem de commit |
| `Alt+Down` / `Alt+Up` | próximo / anterior arquivo da lista (na aba Histórico, da lista de arquivos do commit) |
| `Ctrl+Alt+C` | copiar o caminho do arquivo selecionado (também na lista de arquivos do commit) |
| `Ctrl+Shift+Delete` | descartar as alterações do arquivo selecionado (com confirmação) |
| `Ctrl+O` | abrir o arquivo selecionado no aplicativo padrão |
| `Ctrl+E` | editar o arquivo selecionado aqui mesmo, no lugar do diff (de novo: voltar ao diff) |
| `Ctrl+S` | salvar o arquivo em edição |
| `Ctrl+Alt+B` | blame: autor de cada linha do arquivo selecionado (também na aba Histórico) |
| `Ctrl+Alt+H` | stage (ou unstage, se o arquivo já está em stage) do trecho do diff sob o cursor |
| `Ctrl+Alt+J` | stage (ou unstage) só das linhas selecionadas no diff |
| `Ctrl+Alt+X` | limpar arquivos não rastreados: eles vão para a lixeira, depois de uma prévia |

**Histórico**

| Atalho | Ação |
|--------|------|
| `Ctrl+Shift+C` | copiar o hash completo do commit selecionado |
| `Ctrl+D` | alterna "Todos os arquivos" e o último arquivo |
| `Ctrl+Alt+V` | ver o arquivo selecionado na versão do commit e restaurá-la |
| `Esc` | limpa a busca de commits |

O menu de contexto da lista de commits tem "Copiar hash", "Copiar hash curto", "Reverter commit…", "Criar branch aqui…", "Criar tag…" e "Desfazer commits locais até aqui…" (também como botões acima dos detalhes); o da lista de alterações tem "Copiar caminho", "Abrir arquivo" e "Descartar alterações…".

**Diff**

| Atalho | Ação |
|--------|------|
| `Ctrl+Shift+F` | busca dentro do diff exibido |
| `Enter` / `Shift+Enter` (`F3` / `Shift+F3`) | próximo / anterior resultado |
| `Esc` | fecha a barra de busca |

**Ferramentas** (botão **⚙ Ferramentas** na barra)

| Atalho | Ação |
|--------|------|
| `Ctrl+Shift+K` | cherry-pick de um commit ou intervalo para outra branch |
| `Ctrl+Shift+M` | merge com prévia de conflitos e escolha de arquivos |
| `Ctrl+Shift+S` | stash: guardar e recuperar alterações |
| `Ctrl+Shift+B` | gerenciar branches: trocar, renomear, apagar e criar a partir de remota |
| `Ctrl+Shift+G` | fetch de todos os remotes |
| `Ctrl+Alt+Z` | desfazer o último commit (as alterações ficam em stage) |
| `Ctrl+Alt+E` | corrigir o último commit (mensagem e arquivos em stage), se ainda não foi enviado |
| `Ctrl+Shift+R` | reflog: onde o HEAD já esteve, para voltar a um estado |
| `Ctrl+Shift+D` | comparar duas branches, tags ou commits |
| `Ctrl+Shift+E` | resolver conflitos de merge ou rebase dentro do gitprism |
| `Ctrl+Alt+R` | rebase interativo dos commits locais: reordenar, juntar, editar e descartar |
| `Ctrl+Alt+G` | bisect guiado: achar o commit que introduziu um bug |
| `Ctrl+Alt+U` | usuário do git (nome e e-mail) deste repositório |

**Achar uma ferramenta:** o menu **⚙ Ferramentas** agrupa tudo por assunto (*Trazer commits*, *Reescrever histórico*, *Investigar*, *Branches, stash e limpeza*, *Conflitos e configuração* e *Operação em andamento*). Cada item mostra o nome, uma linha dizendo para que serve e o atalho; itens desabilitados explicam o motivo no tooltip. No topo do menu há dois atalhos: **Todas as ferramentas…** (`Ctrl+Shift+T`) abre uma janela com um cartão por ferramenta (descrição, atalho e botão **Abrir**, com o motivo quando está indisponível) e um campo de busca que filtra os cartões; **Buscar ação…** (`Ctrl+K`) abre a paleta: digite uma palavra (`bug`, `desfazer`, `juntar`, `push`), use `↑`/`↓` e `Enter`. A busca ignora acentos e maiúsculas, aceita várias palavras e também acha pelo que a ferramenta faz, não só pelo nome. A paleta inclui ainda ações gerais (atualizar, pull, push, nova branch, abas).

O menu também tem **Atualizar automaticamente** (ligado por padrão): a lista de alterações se atualiza quando um arquivo muda no disco, e a janela inteira quando HEAD, branches ou o índice mudam (por exemplo, depois de um commit pelo terminal) ou quando a janela volta ao foco. Pastas ignoradas pelo `.gitignore` não são observadas.

**Stash:** a janela lista as alterações guardadas e mostra o diff de cada uma. **Guardar alterações…** roda `git stash push` (com opção de incluir não rastreados); **Aplicar** (`apply`) mantém o stash na lista, **Aplicar e remover** (`pop`) tira; **Apagar…** pede confirmação. Se aplicar der conflito, o stash não é removido e os arquivos aparecem em Conflitos.

**Branches:** lista locais e remotas. Trocar, Renomear (`git branch --move`), Apagar (`git branch --delete`, só se os commits já estiverem em outra branch; o gitprism nunca usa `-D`) e Criar branch local a partir de uma remota (`git switch --create <nome> --track <remota>`). **Fetch** roda `git fetch --all` e diz na barra de status quantos commits você está atrás ou à frente do upstream.

**Cherry-pick:** escolha a branch de origem e a de destino; a lista mostra os commits da origem que faltam no destino. Clique em um commit, Shift+clique para um intervalo ou Ctrl+clique para somar. Os commits são aplicados do mais antigo ao mais novo, depois de confirmar. O gitprism troca para a branch de destino se precisar. Exige árvore de trabalho sem alterações staged/não staged; commits de merge não são aceitos.

**Merge com prévia:** escolha a branch a mesclar na atual. A prévia (`git merge-tree`, sem alterar o repositório) lista os arquivos que mudam, marca os que terão conflito (⚠) e mostra o diff de cada arquivo como ficará após o merge. Com todos os arquivos marcados roda `git merge --no-ff --no-edit`. Com só alguns marcados cria um commit comum só com esses arquivos (a branch de origem não fica marcada como mesclada); arquivos com conflito não entram no merge parcial.

**Conflitos:** quando um merge ou cherry-pick para em conflito, aparece uma faixa no topo com **Resolver conflitos…**, **Continuar** e **Abortar**. Você também pode resolver editando o arquivo e usando **Marcar resolvido** (`git add`) na lista de alterações. Abortar pede confirmação e volta o repositório ao estado anterior.

**Resolver conflitos** (`Ctrl+Shift+E`): a janela lista os arquivos em conflito. Para cada bloco mostra a versão **atual** e a **recebida** lado a lado, com botões **Usar atual**, **Usar recebida** e **Ambas** (nas duas ordens). O campo Resultado pode ser editado à mão. **Salvar e marcar resolvido** só habilita quando todos os blocos têm uma escolha; ele grava o arquivo (mantendo permissões e quebras de linha) e roda `git add`. Se o arquivo mudar no disco enquanto a janela está aberta, o gitprism recusa gravar. **Arquivo todo: atual / recebida** roda `git checkout --ours/--theirs` e **Excluir arquivo** roda `git rm`, ambos com confirmação; servem para conflitos de exclusão. Arquivos binários ou que não são UTF-8 não abrem no resolvedor.

**Desfazer o último commit** (`Ctrl+Alt+Z`, botão abaixo do Commit): roda `git reset --soft HEAD~1`. O commit sai da branch, as alterações dele continuam em stage e a mensagem volta para a caixa de commit (se ela estiver vazia). Fica bloqueado quando o commit já existe em uma branch remota (desfazer exigiria `push --force`), quando é o primeiro commit, quando é um merge e durante merge, cherry-pick ou revert. Nada é perdido: o commit continua no reflog.

**Corrigir o último commit** (`Ctrl+Alt+E`, botão abaixo do Commit e botão **Corrigir commit…** nos detalhes do aba Gráfico): abre uma janela com a mensagem do último commit para editar e a lista dos arquivos em stage, que entram no commit (`git commit --amend`). O hash muda e o commit antigo continua no Reflog. Mesmas travas do desfazer: bloqueado quando o commit já está numa branch remota (exigiria `push --force`), em merge e durante merge, cherry-pick ou revert. Para mudar um commit mais antigo que ainda não foi enviado, use **Desfazer até aqui** e commite de novo (editar commits antigos pede rebase, fora do escopo).

**Rebase interativo** (`Ctrl+Alt+R`, menu **⚙ Ferramentas**): lista os commits locais da branch atual, do mais antigo (no topo) para o mais novo. Para cada um escolha **Manter**, **Mudar mensagem**, **Parar para editar**, **Juntar (squash)**, **Juntar sem a mensagem (fixup)** ou **Descartar**, e use **▲ Subir** / **▼ Descer** para reordenar. **Iniciar rebase** pede confirmação e roda `git rebase --interactive`; o gitprism escreve a lista de passos e nenhum editor abre. O primeiro commit que fica não pode ser squash nem fixup, e o botão só habilita quando o plano muda alguma coisa. Só entram commits que ainda não existem em nenhuma branch remota (o mesmo limite de **Corrigir o último commit**, já que reescrever commits enviados exigiria `push --force`); a lista termina no primeiro merge. Exige branch (não HEAD desanexado) e árvore sem alterações staged/não staged. Se um passo der conflito, ou se você marcou **Parar para editar**, aparece a faixa do topo com **Continuar** e **Abortar**; em conflito use **Resolver conflitos…** (num rebase, "atual" é a base sobre a qual seus commits estão sendo reaplicados e "recebida" é o seu commit). Num commit parado para edição, **Corrigir último commit** e novos commits funcionam normalmente. Mudar mensagem roda `git commit --amend -F` no passo, então os hooks rodam. **Abortar** volta a branch ao estado de antes; depois de concluir, os commits antigos continuam no Reflog.

**Bisect guiado** (`Ctrl+Alt+G`, menu **⚙ Ferramentas**): informe um commit **ruim** (onde o problema existe, normalmente `HEAD`) e um commit **bom** mais antigo (branch, tag, hash ou `HEAD~20`). **Iniciar busca** roda `git bisect start` e troca para um commit do meio; teste o código e responda **✔ Está bom**, **✖ Está ruim** ou **⤼ Pular** (`git bisect good|bad|skip`). A janela mostra o commit atual, quantos faltam testar, e a lista das respostas; no fim aparece o primeiro commit ruim, que pode ser copiado. **■ Encerrar** roda `git bisect reset` e volta para a branch de onde a busca começou. A busca troca de commit a cada passo, então exige árvore sem alterações staged/não staged e nenhuma operação em andamento (a janela explica o motivo quando bloqueia); durante a busca o HEAD fica desanexado. O estado vem do próprio git: se você fechar a janela ou o gitprism, abra o Bisect de novo para continuar. O gitprism não executa comandos de teste por conta própria (não usa `bisect run`).

**Usuário do git** (`Ctrl+Alt+U`, menu **⚙ Ferramentas**): mostra e edita `user.name` e `user.email` só deste repositório (`git config --local`), com o valor global como sugestão e o aviso de quem será o autor dos próximos commits (ou que o git vai recusar commits se nada estiver configurado). **Salvar neste repositório** valida o e-mail (formato `nome@dominio`) e recusa quebras de linha; **Usar a configuração global** remove os valores locais depois de confirmar. A configuração global nunca é alterada e commits já feitos não mudam.

**Reflog** (`Ctrl+Shift+R`): lista onde o HEAD já esteve (commit, checkout, reset, merge…). **Voltar a este estado…** roda `git reset --keep`: move a branch atual para o commit e preserva as alterações locais; se alguma seria sobrescrita, o git recusa e nada muda. O gitprism nunca usa `reset --hard`. **Criar branch aqui…** cria uma branch no commit sem mexer na atual. É a forma de recuperar commits que "sumiram".

**Blame** (`Ctrl+Alt+B`, botão **☰ Blame**): mostra, linha a linha, commit, autor e data (a coluna do commit alterna de cor a cada bloco). Na aba Alterações usa o arquivo no disco, então linhas ainda não commitadas aparecem como "Não commitado"; na aba Histórico usa a versão do commit selecionado. Fica desabilitado para arquivos não rastreados ou em conflito.

**Arquivo em um commit** (`Ctrl+Alt+V`, botão **▤ Ver nesta versão**, na aba Histórico com um arquivo selecionado): mostra o conteúdo do arquivo como era naquele commit. Se o commit apagou o arquivo, mostra a versão anterior. **Restaurar esta versão…** (`git restore --source=<commit> --worktree`) pede confirmação, avisa se o arquivo tem alterações não commitadas e deixa o resultado na aba Alterações, sem commit automático.

**Comparar referências** (`Ctrl+Shift+D`): escolha dois lados (branch local, remota, tag ou qualquer hash digitado; **⇄ Trocar** inverte) e clique em Comparar. Mostra quantos commits existem só em cada lado, a lista de arquivos diferentes (com `+`/`−`) e o diff de cada um ou de todos. A comparação é direta entre as duas pontas; nada é alterado no repositório.

**Gráfico** (`Ctrl+5`): desenha os commits da esquerda (antigos) para a direita (novos). Cada commit é um círculo, cada branch tem sua própria linha e sua própria cor (o nome fica fixo à esquerda e na legenda; linhas de branches já mescladas e apagadas ficam cinza), e as curvas mostram onde uma branch nasce e onde ela volta para outra (merge é círculo vazado). Abaixo do círculo ou acima dele aparecem o assunto e as etiquetas de branch e tag. Commits locais (ainda não enviados) têm um anel tracejado; **↑ Só locais** deixa só eles em destaque. Clique em um commit para ver hash, autor, data, mensagem, arquivos e diff (com **Corrigir commit…** no commit atual, se for local); arraste para rolar. **Todas as branches** (ligado por padrão) inclui branches remotas e tags; **Carregar mais** busca mais 200 commits.

**Comparar branches no gráfico:** o botão **⇄ Comparar branches** abre uma barra com A e B (qualquer branch, tag ou hash; **⇄** troca os lados). O gráfico marca os commits que só existem em A, os que só existem em B e a **base comum** (onde elas se separaram, com um losango), e apaga o resto. A barra diz quantos commits cada lado tem a mais e se um deles pode avançar sem conflito (fast-forward); **Arquivos diferentes…** abre a comparação de arquivos com A e B já preenchidos. O botão direito em um commit tem Ver detalhes, Copiar hash, Comparar com HEAD, Usar como A / B, Destacar esta linha, Criar branch aqui e Criar tag aqui. A comparação só lê o repositório. A aba só lê o repositório e se atualiza junto com as outras.

**Vários repositórios:** a aba **Repositórios** (`Ctrl+4`) mostra cada repositório recente com a branch atual dele; clique duas vezes ou em **Abrir** para trocar, **Abrir outra pasta…** escolhe outro, e **Remover da lista** / **Limpar a lista** só mexem na lista (as pastas não são apagadas). O campo de busca (`Ctrl+F`) filtra por nome, branch ou pasta; Enter seleciona o primeiro resultado e, se for o único, abre. O botão **▤ Repositórios** da barra (`Ctrl+Alt+O` abre uma pasta) também lista os 10 repositórios abertos mais recentemente, guardados entre execuções. Escolher um deles, ou outra pasta, **troca o repositório na mesma tela**, mantendo posição, tamanho e a aba atual. A troca espera a operação em andamento terminar e pede confirmação se houver uma mensagem de commit digitada. Pastas que não existem mais saem da lista; pastas que não são repositórios mostram um erro e o repositório atual continua aberto.

**Issues** (aba ao lado de Histórico): o gitprism lê a URL do remote `origin` e reconhece GitHub (github.com ou GitHub Enterprise) e GitLab (gitlab.com ou servidor próprio com "gitlab" no nome; para outro nome rode `git config gitprism.provider gitlab`). Os botões **Abertas**, **Fechadas** e **Todas** trocam a lista, que vem 30 por vez (**Carregar mais**), da mais recente para a mais antiga; o campo filtra por número, título, autor ou label. Ao clicar em uma issue aparece tudo: título, estado, autor, datas, labels, responsáveis, milestone, a descrição em Markdown e os comentários em ordem. **Abrir no navegador** abre a página da issue. A aba só acessa a rede quando é aberta ou quando você clica em Atualizar; ela só lê, não altera nada no GitHub/GitLab. Pull requests não aparecem.

**Token (chave de acesso):** repositórios públicos funcionam sem token (a GitHub limita a 60 requisições por hora sem ele). Para repositórios privados, clique em **🔑 Token…** e cole uma chave só de leitura: no GitHub um *fine-grained token* com *Issues: Read-only*; no GitLab um *personal access token* com o escopo `read_api`. A chave fica **só neste computador**: no chaveiro do sistema, se o pacote `keyring` estiver instalado (`pip install ".[keyring]"`), ou no arquivo `~/.config/gitprism/tokens.json` com permissão `0600`. Ela é guardada por servidor e só é enviada, por HTTPS, para o servidor dela; redirecionamentos para outro servidor são recusados. Ela nunca vai para o `git config`, para o repositório nem para logs, e o campo é mascarado. **Remover token salvo** apaga a chave. Também é possível usar as variáveis `GITHUB_TOKEN`/`GH_TOKEN` (github.com) e `GITLAB_TOKEN` (gitlab.com), que não são gravadas.

**Descartar alterações** (`Ctrl+Shift+Delete`) pede confirmação (o botão padrão é Cancelar) e não pode ser desfeito. Em "Não staged" roda `git restore --worktree -- <arquivo>`; em "Staged" roda `git restore --staged --worktree --source=HEAD -- <arquivo>`, o que também descarta alterações não staged do mesmo arquivo. Fica desabilitado para arquivos não rastreados, em conflito e, em repositório sem commits, para arquivos staged.

**Editar arquivo** (`Ctrl+E`, botão **✎ Editar arquivo** acima do diff): troca o diff por um editor de texto com o arquivo do disco. **Salvar** (`Ctrl+S`) grava o arquivo (mantendo permissões e quebras de linha) e o diff se atualiza; **← Voltar ao diff** volta, pedindo confirmação se houver edições não salvas (também ao sair ou trocar de repositório). Enquanto edita, a lista de arquivos fica travada. Só arquivos de texto UTF-8 de até 1 MB que existem no disco; fica desabilitado para arquivos em conflito (use o resolvedor) e apagados. Se o arquivo mudar no disco enquanto você edita, o gitprism recusa gravar. A edição vai para o disco; use Stage depois para incluí-la no commit.

**Abrir:** `Ctrl+O` só abre arquivos que existem e ficam dentro do repositório (symlinks que apontam para fora são recusados); caso contrário a barra de status explica o motivo.

**Histórico:** ao selecionar um commit, a lista de arquivos mostra status (A/M/D/R/T), `origem → destino` em renomeações e linhas `+`/`−` (`bin` para binários). Clique em um arquivo para ver só o diff dele, ou em "Todos os arquivos" para ver tudo com um cabeçalho por arquivo. Acima do diff, **Diff**, **Versão nova** e **Versão antiga** escolhem o que aparecer para o arquivo selecionado: só as diferenças, o arquivo inteiro como ficou depois do commit, ou como estava antes dele (no pai do commit; em renomeações, com o nome antigo). A escolha continua valendo ao trocar de arquivo ou de commit; arquivo criado no commit não tem versão antiga e arquivo excluído não tem versão nova. Merge mostra o diff contra o primeiro pai; o commit raiz aparece todo como adicionado.

**Commits locais:** commits que ainda não foram enviados (push) para nenhum remote aparecem com **↑** e em destaque na coluna Hash, e o rodapé diz quantos são. Marque **↑ Só commits locais** para listar só eles (sem remote configurado a opção fica desabilitada, já que tudo é local). Para tirar commits locais da branch, selecione o mais antigo que quer desfazer e use **↶ Desfazer até aqui** (botão acima dos detalhes ou menu de contexto): roda `git reset --soft` para o commit anterior a ele, e as alterações de todos os commits desfeitos ficam em stage na aba Alterações. Só funciona em commits marcados com ↑, sem merge no meio; nada é perdido, os commits continuam no Reflog.

**Grafo:** a coluna Assunto desenha as linhas das branches no estilo do gitk (onde se separam e se juntam; merge aparece como círculo vazado) e etiquetas coloridas de branch local, remota, tag e HEAD. Marque **Todas as branches** para ver o histórico de todas as branches, remotas e tags juntas. Com uma busca ativa o grafo fica oculto.

**Ações no commit:** **Reverter** cria um commit novo que desfaz o selecionado (`git revert --no-edit`; merge é revertido contra o primeiro pai) e exige árvore limpa; em conflito aparece a faixa Continuar/Abortar. **Branch daqui** cria uma branch no commit (com opção de trocar para ela). **Tag** cria uma tag leve, ou anotada se tiver mensagem.

**Busca no histórico:** o campo no topo da aba filtra por Mensagem, Autor (nome ou e-mail), Hash (prefixo hexadecimal de 4 a 64 caracteres) ou Arquivo (caminho literal, sem seguir renomeações). Mensagem e Autor ignoram maiúsculas e tratam o texto como literal. A busca roda 300 ms após a última tecla, em thread, e mantém a paginação de 200 commits. Trocar de branch limpa o filtro.

**Lista de alterações:** cada arquivo mostra uma etiqueta colorida de status (`M` modificado, `A` novo, `D` apagado, `R` renomeado, `?` não rastreado, `!` conflito), o nome em destaque com a pasta em cinza ao lado, e `+N −N` com as linhas adicionadas e removidas (`bin` para binários; arquivos não rastreados contam as linhas do arquivo, até 512 KB). A caixa à esquerda de cada arquivo faz stage/unstage com um clique. Ao passar o mouse na linha aparecem os botões **↗** abrir, **⧉** copiar caminho e **⌫** descartar (em arquivos não rastreados, **⊘** ignorar). Os títulos dos grupos têm o link **Stage tudo** / **Unstage tudo**, que age só naquele grupo. Acima da lista, uma linha resume o total (`5 arquivos · 2 em stage · +34 −12`), e o botão **⋯** expande ou recolhe os grupos e abre **Limpar arquivos não rastreados…**.

**Commit:** abaixo da mensagem, o contador mostra o tamanho do assunto (`Assunto: 23/72`, com aviso acima de 72) e quantos arquivos estão em stage. O botão **▾** ao lado de Commit tem **Commit e push** (`Ctrl+Shift+Enter`: faz o commit e, se der certo, o push; sem upstream pede confirmação como o push normal), **Corrigir último commit…**, **Desfazer último commit** e **Reaproveitar mensagem anterior** (as últimas 10 mensagens do histórico).

**Stage por trecho e por linha:** num arquivo modificado, os botões **＋ Trecho** (`Ctrl+Alt+H`) e **＋ Linhas** (`Ctrl+Alt+J`) acima do diff fazem stage só do trecho (hunk) sob o cursor ou só das linhas selecionadas; a barra azul na margem do diff marca o trecho ativo e o indicador diz `Trecho 2 de 5`. Em arquivo que já está em stage os mesmos botões viram **－** e tiram o trecho ou as linhas do stage. É um `git apply --cached` de um patch montado a partir do diff; a árvore de trabalho nunca é alterada. O diff é lido de novo antes de aplicar e, se o arquivo mudou desde que foi exibido, nada é aplicado. Não vale para arquivos binários, renomeados, não rastreados nem para diffs truncados (faça o stage do arquivo inteiro), e a seleção precisa ficar dentro de um só trecho. Arquivos com quebra de linha CRLF podem ser recusados pelo git.

**Ignorar (`.gitignore`):** no menu de contexto de um arquivo não rastreado, **Ignorar este arquivo**, **Ignorar todos os arquivos com esta extensão** e **Ignorar a pasta deste arquivo** acrescentam a regra ao `.gitignore` da raiz (criado se não existir; regra repetida não duplica, nomes com `#`, `[`, `*` ou espaço são escapados). Depois o gitprism confere com `git check-ignore` e avisa se outra regra ainda libera o arquivo.

**Limpar não rastreados** (`Ctrl+Alt+X`, botão **⋯**): lista os arquivos que o git não conhece e não estão no `.gitignore`, todos marcados; **Mover para a lixeira** manda os marcados para a lixeira do sistema (dá para recuperar de lá) e remove as pastas que ficarem vazias. O gitprism não apaga arquivos: se a lixeira recusar um, ele diz qual. Só entram arquivos que ainda são não rastreados no momento de limpar.

**Filtro de arquivos:** o campo acima da lista de alterações (`Ctrl+F`) mostra só os arquivos cujo caminho contém o texto, sem diferenciar maiúsculas; `Esc` limpa.

**Busca no diff:** `Ctrl+Shift+F` abre a barra no painel de diff, com contagem (`3 de 12`) e destaque de todas as ocorrências.

Sem display (por exemplo SSH sem `-X` ou contêiner), o gitprism imprime `gitprism: nenhum display gráfico disponível (defina DISPLAY ou WAYLAND_DISPLAY). Execute em uma sessão gráfica.` e sai com código 1. Fora de um repositório git, sai com código 2.

Fora do escopo: rebase de commits que já foram enviados a um remote, e `bisect run`. O gitprism nunca usa `--force`, `--no-verify`, `git branch -D` nem `reset --hard`; `--amend` só aparece em **Corrigir o último commit** e no **Rebase interativo**, e nunca em commit já enviado.

## Desenvolvimento

```bash
QT_QPA_PLATFORM=offscreen pytest --cov=gitprism.git && ruff check . && mypy
```

## Licença

Copyright (c) 2026 Lucas Castilho Vieira. Todos os direitos reservados.

Você pode instalar e usar o gitprism, inclusive no trabalho. Não é permitido modificar, redistribuir ou publicar versões modificadas sem autorização por escrito do autor. Os termos completos estão em [LICENSE](LICENSE).
