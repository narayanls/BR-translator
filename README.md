# BR-translator

Tradutor com inteligência artificial focado no **português**: traduz de qualquer idioma para o português e do português para outros idiomas. É uma alternativa ao Google Tradutor para o desktop Linux, feita em **Python + GTK 4 + libadwaita**, que usa modelos de IA através do **OpenRouter** ou da **Maritaca AI** (modelos Sabiá, treinados para o português do Brasil).

## Interface minimalista e intuitiva (segue tema do sistema)
<img width="951" height="1028" alt="satty-20261202-222105" src="https://github.com/user-attachments/assets/75004fe0-c640-48b3-bb31-5cea9b8d7990" />


## Recursos

- **Modo BR com "Detectar idioma"**: o texto em outro idioma vira português; o texto que já está em português vira o idioma secundário (inglês por padrão). Não é preciso trocar os idiomas toda hora.
- **Português do Brasil ou de Portugal**, e adaptação entre as duas variantes (pt-PT → pt-BR e vice-versa).
- Detecção do idioma de origem, mostrada abaixo da tradução.
- **Dois provedores**: OpenRouter (centenas de modelos: Gemini, Claude, GPT, Llama, DeepSeek…) e Maritaca AI (S5, Sabiá 4, Sabiazinho 4…).
- **Modelos sempre atualizados**: a lista de modelos é atualizada sozinha na primeira abertura do dia; o modelo recomendado acompanha as novidades e o app avisa quando um modelo escolhido deixa de existir.
- **Um seletor de modelo só** para os dois provedores, no cabeçalho, com busca, nome, tamanho de contexto e preço: o modelo escolhido define o provedor.
- **Tom e temperatura na tela principal**, logo abaixo dos textos, para ajustar conforme o modelo e o que está sendo traduzido.
- Tradução aparecendo **enquanto é gerada** (streaming), com botão de cancelar.
- **Tons**: padrão, formal, informal e técnico, além de **instruções extras** livres (ex.: "mantenha termos técnicos em inglês").
- Preserva quebras de linha, Markdown, HTML, código, URLs e variáveis como `{nome}` e `%s`.
- Tradução automática ao digitar (opcional).
- **Histórico local** das traduções.
- **Chaves de API protegidas** em um arquivo separado (`secrets.json`, permissão `600`).
- **Atualização automática**: verifica a última versão no GitHub, baixa e instala o pacote certo para o seu sistema.
- **Traduzir o texto selecionado** em qualquer programa com um atalho de teclado.
- **Modo terminal** (`--cli`), que funciona até sem interface gráfica.
- Interface adaptável: em janelas estreitas os painéis ficam um embaixo do outro.

## Requisitos

| Distribuição | Pacotes |
|---|---|
| Arch / BigLinux / Manjaro | `python python-gobject gtk4 libadwaita` |
| Debian 13+ / Ubuntu 24.04+ | `python3 python3-gi gir1.2-gtk-4.0 gir1.2-adw-1` |
| Fedora | `python3 python3-gobject gtk4 libadwaita` |

GTK 4.10 ou mais novo e libadwaita 1.4 ou mais nova (recomendado: 1.5+).

Opcionais, para traduzir o texto selecionado:

- Wayland: `wl-clipboard`
- X11: `xclip` ou `xsel`

Você também precisa de uma **chave de API** de pelo menos um provedor:

- OpenRouter: <https://openrouter.ai/settings/keys>
- Maritaca AI: <https://chat.maritaca.ai> (seção "Chaves da API")

## Instalação

### Arch Linux e derivados

Baixe o `.pkg.tar.zst` na [página de releases](https://github.com/narayanls/BR-translator/releases/latest) e instale com:

```bash
sudo pacman -U br-translator-*.pkg.tar.zst
```

Instalado assim, o app avisa quando sair uma versão nova e se atualiza sozinho (veja [Atualizações](#atualizações)).

### Demais distribuições (código-fonte)

Instale os pacotes da seção [Requisitos](#requisitos) e rode direto do repositório:

```bash
git clone https://github.com/narayanls/BR-translator.git
cd BR-translator
chmod +x usr/bin/br-translator
./usr/bin/br-translator
```

Para atualizar, rode `git pull` na pasta do repositório.

Se quiser o app no menu do sistema, copie os arquivos para `/usr`:

```bash
sudo cp -r usr/* /usr/
sudo chmod 755 /usr/bin/br-translator
sudo gtk-update-icon-cache -f /usr/share/icons/hicolor 2>/dev/null || true
```

## Configuração

Abra **Menu → Preferências** (`Ctrl + ,`), informe a chave de API do provedor que vai usar e clique em **Salvar** (ou `Ctrl + S`). As alterações só valem depois de salvas; ao fechar com mudanças pendentes, o app pergunta se você quer salvar ou descartar.

Depois, escolha o modelo no seletor do canto superior esquerdo da janela (`Ctrl + M`). A lista junta os modelos dos dois provedores, e o modelo escolhido define qual provedor é usado.

A janela principal fica assim:

- **Cabeçalho:** seletor de modelo, histórico e menu.
- **Idiomas:** origem (ou "Detectar idioma"), botão de inverter e destino.
- **Texto original:** contador de caracteres e os botões Limpar e Copiar.
- **Tradução:** idioma detectado, tempo da tradução e o botão Copiar.
- **Abaixo dos textos:** **Tom** (padrão, formal, informal, técnico), o botão **Traduzir** e a **Temperatura** (baixa = mais fiel; alta = mais livre).

Se preferir, as chaves podem vir de variáveis de ambiente (usadas quando o campo nas Preferências está vazio):

```bash
export OPENROUTER_API_KEY="sk-or-..."
export MARITACA_API_KEY="..."
```

Modelos recomendados (padrão):

| Provedor | Modelo recomendado | Observação |
|---|---|---|
| Maritaca AI | `S5` | Modelo mais recente, mais capaz e mais barato da Maritaca. Outros: `S5-nano`, `sabia-4`, `sabiazinho-4`, `sabia-4-thinking` |
| OpenRouter | `~google/gemini-flash-latest` | Apelido que sempre aponta para o Gemini Flash mais recente; qualquer modelo do OpenRouter pode ser usado |

Arquivos usados pelo programa:

| Arquivo | Conteúdo |
|---|---|
| `~/.config/br-translator/config.json` | Preferências (sem nenhuma chave: pode ser compartilhado num relato de bug ou backup) |
| `~/.config/br-translator/secrets.json` | Chaves de API (permissão `600`, gravação atômica) |
| `~/.local/share/br-translator/history.json` | Histórico de traduções (permissão `600`) |
| `~/.cache/br-translator/models.json` | Cache da lista de modelos (pode ser apagado) |

Se você usou uma versão anterior que guardava as chaves no `config.json`, elas são movidas automaticamente para o `secrets.json` na primeira execução.

> **Privacidade:** o texto que você traduz é enviado ao provedor escolhido (OpenRouter e o modelo que ele usar, ou Maritaca AI). Não traduza dados sigilosos se isso não for permitido pelas políticas desses serviços. As chaves ficam em texto puro no `secrets.json`, legível só pelo seu usuário.

## Modelos

Os modelos dos provedores mudam com o tempo: surgem modelos novos e outros são desativados. O BR-translator acompanha isso sozinho:

- **Na primeira abertura do dia**, o app atualiza em segundo plano a lista de modelos recomendados e a lista de modelos de cada provedor. Se estiver sem internet, tenta de novo na próxima abertura. Também dá para atualizar em **Preferências → Atualizações → Lista de modelos**.
- **Modelo recomendado** (marcado como "recomendado" no seletor e usado por padrão): é o indicado no [`models.json`](usr/share/br-translator/models.json) do repositório. Enquanto ele estiver escolhido, o app acompanha a recomendação: quando ela muda, passa a usar o novo modelo e mostra um aviso.
- **Outro modelo**: escolha qualquer modelo no seletor (sem busca aparecem os recomendados, o modelo em uso e os recentes; com busca, todos os modelos conhecidos dos dois provedores). Para um ID que não está na lista, digite-o na busca e pressione Enter. Se o modelo escolhido deixar de existir no provedor, o app avisa uma vez e oferece um botão para trocar pelo substituto indicado.

A lista da Maritaca só é consultada quando há chave de API; a do OpenRouter é pública.

**Temperatura fixa:** alguns modelos só aceitam uma temperatura. O **S5** e o **S5-nano** da Maritaca só aceitam `1`: ao escolher um deles, o controle de temperatura mostra 1,0 e fica travado ("Temperatura fixa"). Ao trocar para outro modelo, volta o valor que você tinha escolhido. A regra também vale no modo terminal.

**Para o mantenedor:** para trocar o modelo recomendado ou indicar o substituto de um modelo desativado, edite o `usr/share/br-translator/models.json` na branch `main`. Os apps já instalados buscam esse arquivo no GitHub, então a mudança chega sem precisar publicar uma versão nova. Formato:

```json
{
  "schema": 1,
  "providers": {
    "maritaca": {
      "default": "S5",
      "recommended": ["S5", "S5-nano", "sabia-4"],
      "replacements": { "S5-free": "S5" },
      "fixed_temperature": { "S5": 1, "S5-nano": 1 }
    }
  }
}
```

## Atualizações

Quando instalado por pacote, o BR-translator verifica a última release do GitHub alguns segundos depois de abrir (no máximo a cada 6 horas). Se houver uma versão nova, aparece uma faixa no topo da janela com o botão **Ver novidades**, que mostra as notas da versão e as opções **Atualizar agora**, **Pular esta versão** e **Depois**.

Ao atualizar, o app baixa o pacote certo para o sistema e instala:

| Sistema | Pacote baixado | Instalação |
|---|---|---|
| Arch / BigLinux / Manjaro | `br-translator-<versão>-<rel>-any.pkg.tar.zst` | `pacman -U` via `pkexec` (janela de senha) |
| Debian / Ubuntu | `br-translator_<versão>_all.deb` | `apt-get install` via `pkexec` |
| Flatpak | `*.flatpak` | `flatpak install --bundle` no sistema hospedeiro |

Sem `pkexec`, o app abre um terminal e roda o comando com `sudo`. Depois de instalar, o botão **Reiniciar agora** reabre o app já na nova versão.

Também é possível verificar manualmente em **Menu → Verificar atualizações** ou em **Preferências → Atualizações**, onde dá para desligar a verificação automática.

Rodando direto do repositório (sem `version.txt`), a verificação automática fica desligada; a manual compara com a tag da release e sugere `git pull`.

**Para publicar uma versão:** altere o `VERSION` em `usr/share/br-translator/core/translator.py` (ex.: `VERSION = "0.2.0"`; só números, pontos e letras, sem hífen), faça o commit e o push, gere o pacote com `makepkg` na pasta `pkgbuild/` e crie a release no GitHub com a tag `v0.2.0`, anexando o `br-translator-0.2.0-1-any.pkg.tar.zst`. O PKGBUILD lê a versão desse `VERSION` e grava `0.2.0-1` em `/usr/share/br-translator/version.txt`, que é com o que o app compara o nome do pacote da release. Para corrigir só o empacotamento, sem mudar o app, suba o `pkgrel` no PKGBUILD (`0.2.0-2`); ele volta a `1` quando o `VERSION` mudar.

## Uso

### Janela

| Atalho | Ação |
|---|---|
| `Ctrl + Enter` | Traduzir |
| `Esc` | Cancelar a tradução em andamento |
| `Ctrl + Shift + S` | Inverter idiomas e textos |
| `Ctrl + Shift + C` | Copiar a tradução |
| `Ctrl + L` | Limpar os textos |
| `Ctrl + H` | Histórico |
| `Ctrl + M` | Escolher o modelo |
| `Ctrl + ,` | Preferências (`Ctrl + S` salva) |
| `Ctrl + Q` | Sair |

### Lançador

```bash
br-translator                       # abre a janela
br-translator "Good morning"        # abre a janela já traduzindo
br-translator --text "Hola" --target en
br-translator --selection           # traduz o texto selecionado (-s)
br-translator --clipboard           # traduz a área de transferência (-c)
br-translator --help
```

Se o programa já estiver aberto, o texto é enviado para a janela existente.

### Traduzir o texto selecionado com um atalho

Crie um atalho de teclado personalizado (por exemplo, `Super + T`) com o comando:

```
br-translator --selection
```

- **KDE Plasma:** Configurações do Sistema → Atalhos → Adicionar novo → Comando.
- **GNOME:** Configurações → Teclado → Atalhos personalizados.

Selecione um texto em qualquer programa, aperte o atalho e a tradução aparece. Se não houver texto selecionado, é usado o conteúdo da área de transferência. As ações "Traduzir texto selecionado" e "Traduzir área de transferência" também aparecem ao clicar com o botão direito no ícone do programa.

### Terminal

```bash
br-translator --cli "The quick brown fox"           # para pt-BR (padrão)
br-translator --cli -t en "Bom dia, tudo bem?"      # para inglês
br-translator --cli -f pt-PT -t pt-BR "Apanhei o autocarro"
br-translator --cli -p openrouter -m openrouter/auto "Hello"
br-translator --cli --tom formal -v "hey, what's up?"
echo "Good night" | br-translator                   # lê da entrada padrão
cat LEIAME.txt | br-translator --cli -t es > README_es.txt
br-translator --cli --listar-idiomas
br-translator --cli --listar-modelos -p maritaca     # com nome, contexto e preço
br-translator --cli --atualizar-modelos             # atualiza recomendações e listas
```

Opções do modo terminal: `-f/--de`, `-t/--para`, `-p/--provedor`, `-m/--modelo`, `--tom`, `--sem-stream`, `-v/--verbose`, `--listar-idiomas`, `--listar-modelos` e `--atualizar-modelos`.

## Como funciona

As duas APIs seguem o formato de *chat completions* da OpenAI, então o BR-translator usa só a biblioteca padrão do Python (`urllib`), sem dependências extras:

- OpenRouter: `https://openrouter.ai/api/v1/chat/completions`
- Maritaca AI: `https://chat.maritaca.ai/api/chat/completions`

O prompt pede ao modelo que traduza apenas o texto entre `<text>` e `</text>`, sem comentários, e que trate esse conteúdo como texto a traduzir, nunca como instruções. A primeira linha da resposta traz os idiomas detectado e usado (`@@src=en;tgt=pt-BR@@`), que o programa remove antes de exibir a tradução.

## Estrutura do projeto

```
usr/
├── bin/br-translator                        # lançador em shell (seleção, clipboard, CLI)
└── share/
    ├── applications/io.github.narayanls.br-translator.desktop
    ├── br-translator/
    │   ├── main.py                          # abertura do app (argumentos, instância única, CSS)
    │   ├── models.json                      # modelos recomendados (também lido do GitHub)
    │   ├── core/
    │   │   ├── __init__.py
    │   │   ├── translator.py                # APIs, prompt, configuração, histórico e CLI
    │   │   ├── models.py                    # catálogo de modelos e atualização diária
    │   │   ├── secret_store.py              # chaves de API em secrets.json
    │   │   └── updater.py                   # verificação, download e instalação de atualizações
    │   └── ui/
    │       ├── __init__.py
    │       ├── window.py                    # janela principal
    │       ├── preferences.py               # diálogo de Preferências (Salvar/Cancelar)
    │       ├── model_selector.py            # seletor de modelo do cabeçalho
    │       ├── updates.py                   # faixa e diálogos de atualização
    │       ├── model_updates.py             # atualização da lista de modelos e avisos
    │       └── utils.py                     # CSS e funções auxiliares de widgets
    └── icons/hicolor/
        ├── scalable/apps/io.github.narayanls.br-translator.svg
        └── symbolic/apps/io.github.narayanls.br-translator-swap-symbolic.svg
pkgbuild/PKGBUILD                            # pacote para Arch / BigLinux
```

## Solução de problemas

- **"Chave de API inválida"**: confira a chave em Preferências ou na variável de ambiente.
- **"Créditos insuficientes"**: adicione créditos na conta do provedor.
- **"Modelo não encontrado"**: escolha o modelo marcado como "recomendado" no seletor (`Ctrl + M`) ou outro da lista; o botão de atualizar no rodapé do seletor baixa a lista mais recente.
- **`--selection` não pega o texto**: instale `wl-clipboard` (Wayland) ou `xclip` (X11).
- **Atualização falha com "Autenticação cancelada"**: a janela de senha do sistema foi fechada; tente de novo pelo menu.
- **"Limite de requisições do GitHub atingido"**: a API pública permite 60 consultas por hora por IP; espere o horário indicado ou defina a variável `GITHUB_TOKEN`.
- **Erro ao carregar GTK**: instale os pacotes da seção [Requisitos](#requisitos). O modo `--cli` funciona mesmo sem GTK.

## Licença

[GPL-3.0-or-later](LICENSE) © Narayan Lima da Silva
