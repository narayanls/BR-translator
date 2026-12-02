# BR-translator

Tradutor com inteligência artificial focado no **português**: traduz de qualquer idioma para o português e do português para outros idiomas. É uma alternativa ao Google Tradutor para o desktop Linux, feita em **Python + GTK 4 + libadwaita**, que usa modelos de IA através do **OpenRouter** ou da **Maritaca AI** (modelos Sabiá, treinados para o português do Brasil).

## Recursos

- **Modo BR com "Detectar idioma"**: o texto em outro idioma vira português; o texto que já está em português vira o idioma secundário (inglês por padrão). Não é preciso trocar os idiomas toda hora.
- **Português do Brasil ou de Portugal**, e adaptação entre as duas variantes (pt-PT → pt-BR e vice-versa).
- Detecção do idioma de origem, mostrada abaixo da tradução.
- **Dois provedores**: OpenRouter (centenas de modelos: Gemini, Claude, GPT, Llama, DeepSeek…) e Maritaca AI (Sabiá 4, Sabiazinho 4, S5…).
- Lista de modelos carregada direto da API, com busca.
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

### Arch Linux / BigLinux (PKGBUILD)

```bash
git clone https://github.com/narayanls/BR-translator.git
cd BR-translator/pkgbuild
makepkg -si
```

### Rodar direto do repositório (qualquer distribuição)

```bash
git clone https://github.com/narayanls/BR-translator.git
cd BR-translator
chmod +x usr/bin/br-translator
./usr/bin/br-translator
```

### Instalação manual no sistema

```bash
sudo cp -r usr/* /usr/
sudo chmod 755 /usr/bin/br-translator
sudo gtk-update-icon-cache -f /usr/share/icons/hicolor 2>/dev/null || true
```

## Configuração

Abra **Menu → Preferências** (`Ctrl + ,`) e informe a chave de API e o modelo do provedor que vai usar. Escolha o provedor no seletor do canto superior esquerdo da janela.

Se preferir, as chaves podem vir de variáveis de ambiente (usadas quando o campo nas Preferências está vazio):

```bash
export OPENROUTER_API_KEY="sk-or-..."
export MARITACA_API_KEY="..."
```

Modelos padrão:

| Provedor | Modelo padrão | Observação |
|---|---|---|
| Maritaca AI | `sabia-4` | Outros: `sabiazinho-4` (mais barato), `S5`, `S5-nano`, `sabia-4-thinking` |
| OpenRouter | `~google/gemini-flash-latest` | Apelido que sempre aponta para o Gemini Flash mais recente; qualquer modelo do OpenRouter pode ser usado |

Arquivos usados pelo programa:

| Arquivo | Conteúdo |
|---|---|
| `~/.config/br-translator/config.json` | Preferências (sem nenhuma chave: pode ser compartilhado num relato de bug ou backup) |
| `~/.config/br-translator/secrets.json` | Chaves de API (permissão `600`, gravação atômica) |
| `~/.local/share/br-translator/history.json` | Histórico de traduções (permissão `600`) |

Se você usou uma versão anterior que guardava as chaves no `config.json`, elas são movidas automaticamente para o `secrets.json` na primeira execução.

> **Privacidade:** o texto que você traduz é enviado ao provedor escolhido (OpenRouter e o modelo que ele usar, ou Maritaca AI). Não traduza dados sigilosos se isso não for permitido pelas políticas desses serviços. As chaves ficam em texto puro no `secrets.json`, legível só pelo seu usuário.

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

**Para publicar uma versão:** crie uma release no GitHub e anexe o pacote gerado pelo `makepkg` (o nome do arquivo precisa manter o formato acima, porque a versão é lida dele). O PKGBUILD grava a mesma versão em `/usr/share/br-translator/version.txt`, que é com o que o app compara.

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
| `Ctrl + ,` | Preferências |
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
br-translator --cli --listar-modelos -p maritaca
```

Opções do modo terminal: `-f/--de`, `-t/--para`, `-p/--provedor`, `-m/--modelo`, `--tom`, `--sem-stream`, `-v/--verbose`, `--listar-idiomas` e `--listar-modelos`.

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
    │   ├── core/
    │   │   ├── __init__.py
    │   │   ├── translator.py                # APIs, prompt, configuração, histórico e CLI
    │   │   ├── secret_store.py              # chaves de API em secrets.json
    │   │   └── updater.py                   # verificação, download e instalação de atualizações
    │   └── ui/
    │       ├── __init__.py
    │       ├── window.py                    # janela principal
    │       ├── preferences.py               # diálogo de Preferências
    │       ├── updates.py                   # faixa e diálogos de atualização
    │       └── utils.py                     # CSS e funções auxiliares de widgets
    └── icons/hicolor/
        ├── scalable/apps/io.github.narayanls.br-translator.svg
        └── symbolic/apps/io.github.narayanls.br-translator-swap-symbolic.svg
pkgbuild/PKGBUILD                            # pacote para Arch / BigLinux
```

## Solução de problemas

- **"Chave de API inválida"**: confira a chave em Preferências ou na variável de ambiente.
- **"Créditos insuficientes"**: adicione créditos na conta do provedor.
- **"Modelo não encontrado"**: use o botão de lista ao lado do campo "Modelo" para escolher um modelo disponível.
- **`--selection` não pega o texto**: instale `wl-clipboard` (Wayland) ou `xclip` (X11).
- **Atualização falha com "Autenticação cancelada"**: a janela de senha do sistema foi fechada; tente de novo pelo menu.
- **"Limite de requisições do GitHub atingido"**: a API pública permite 60 consultas por hora por IP; espere o horário indicado ou defina a variável `GITHUB_TOKEN`.
- **Erro ao carregar GTK**: instale os pacotes da seção [Requisitos](#requisitos). O modo `--cli` funciona mesmo sem GTK.

## Licença

[GPL-3.0-or-later](LICENSE) © Narayan Lima da Silva
