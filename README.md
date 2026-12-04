# BR-translator

[![Downloads](https://img.shields.io/github/downloads/narayanls/BR-translator/total?label=downloads&color=brightgreen)](https://github.com/narayanls/por-ai/releases)

Tradutor com inteligência artificial focado no **português**: traduz de qualquer idioma para o português e do português para outros idiomas. É uma alternativa ao Google Tradutor para o desktop Linux, feita em **Python + GTK 4 + libadwaita**, que usa modelos de IA através do **OpenRouter** ou da **Maritaca AI** (modelos Sabiá, treinados para o português do Brasil).

## Interface minimalista e intuitiva (segue tema do sistema)


https://github.com/user-attachments/assets/5d89d9a8-0981-41e6-a425-0b71ab10a9a8



## Recursos

- **Modo BR com "Detectar idioma"**: o texto em outro idioma vira português; o texto que já está em português vira o idioma secundário (inglês por padrão). Não é preciso trocar os idiomas toda hora.
- **Português do Brasil ou de Portugal**, e adaptação entre as duas variantes (pt-PT → pt-BR e vice-versa).
- Detecção do idioma de origem, mostrada abaixo da tradução.
- **Dois provedores**: OpenRouter (centenas de modelos: Gemini, Claude, GPT, Llama, DeepSeek…) e Maritaca AI (S5, Sabiá 4, Sabiazinho 4…).
- **IA local (opcional)**: traduz sem internet com o **Gemma 4 26B A4B** pelo llama.cpp, mesmo em GPUs de 4 a 8 GB (veja [IA local](#ia-local)); também há o Gemma 4 E4B e o E2B para máquinas mais modestas, ou um servidor próprio (Ollama, LM Studio).
- **Modelos sempre atualizados**: a lista de modelos é atualizada sozinha na primeira abertura do dia; o modelo recomendado acompanha as novidades e o app avisa quando um modelo escolhido deixa de existir.
- **Um seletor de modelo só** para os dois provedores, no cabeçalho, com busca, nome, tamanho de contexto e preço: o modelo escolhido define o provedor.
- **Tom e temperatura na tela principal**, logo abaixo dos textos, para ajustar conforme o modelo e o que está sendo traduzido.
- Tradução aparecendo **enquanto é gerada** (streaming), com botão de cancelar.
- **Tons**: padrão, formal, informal e técnico, além de **instruções extras** livres (ex.: "mantenha termos técnicos em inglês").
- Preserva quebras de linha, Markdown, HTML, código, URLs e variáveis como `{nome}` e `%s`.
- Tradução automática ao digitar (opcional).
- **Histórico local** das traduções.
- **Leitura em voz alta local** com o [Piper](https://github.com/OHF-Voice/piper1-gpl) (opcional): botão **Ouvir** no texto original e na tradução, na voz do idioma de cada texto, sem enviar nada para a internet.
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

GTK 4.10 ou mais novo e libadwaita 1.4 ou mais nova (recomendado: 1.5+). Os pacotes `.pkg.tar.zst` e `.deb` já instalam essas dependências sozinhos; a lista acima é para quem roda pelo código-fonte.

Opcionais, para traduzir o texto selecionado:

- Wayland: `wl-clipboard`
- X11: `xclip` ou `xsel`

Opcionais, para ouvir os textos (veja [Leitura em voz alta](#leitura-em-voz-alta)):

- Piper: no Arch, **um** destes pacotes do AUR: `piper-tts`, `piper-tts-bin` ou `piper-tts-git`; no Debian/Ubuntu e demais, `pipx install piper-tts`
- Tocador de áudio: `paplay` (`libpulse` no Arch, `pulseaudio-utils` no Debian/Ubuntu), `pw-cat` (PipeWire) ou `aplay` (`alsa-utils`)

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

### Debian, Ubuntu e derivados

Requer Debian 13+, Ubuntu 24.04+ ou derivados equivalentes (Linux Mint 22+, Zorin OS 18+, Pop!_OS 24.04+…), por causa da libadwaita 1.4.

Baixe o `.deb` na [página de releases](https://github.com/narayanls/BR-translator/releases/latest) e instale com:

```bash
sudo apt install ./br-translator_*_all.deb
```

O `apt` instala as dependências automaticamente. Também é possível abrir o `.deb` com dois cliques na central de programas da sua distribuição.

Assim como no Arch, o app avisa quando sair uma versão nova e se atualiza sozinho. Para remover:

```bash
sudo apt remove br-translator
```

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
- **Texto original:** contador de caracteres e os botões Ouvir, Limpar e Copiar.
- **Tradução:** idioma detectado, tempo da tradução e os botões Ouvir e Copiar.
- **Abaixo dos textos:** **Tom** (padrão, formal, informal, técnico), o botão **Traduzir** e a **Temperatura** (baixa = mais fiel; alta = mais livre).


Modelos recomendados (padrão):

| Provedor | Modelo recomendado | Observação |
|---|---|---|
| Maritaca AI | `S5` | Modelo mais recente, mais capaz e mais barato da Maritaca. Outros: `S5-nano`, `sabia-4`, `sabiazinho-4`, `sabia-4-thinking` |
| OpenRouter | `~deepseek/deepseek-flash-latest` | Apelido que sempre aponta para o Gemini Flash mais recente; qualquer modelo do OpenRouter pode ser usado |

> **Privacidade:** o texto que você traduz é enviado ao provedor escolhido (OpenRouter e o modelo que ele usar, ou Maritaca AI). Com a **IA local**, nada sai do computador. Não traduza dados sigilosos se isso não for permitido pelas políticas desses serviços. As chaves ficam em texto puro no `secrets.json`, legível só pelo seu usuário.

## Modelos

Os modelos dos provedores mudam com o tempo: surgem modelos novos e outros são desativados. O BR-translator acompanha isso sozinho:

- **Na primeira abertura do dia**, o app atualiza em segundo plano a lista de modelos recomendados e a lista de modelos de cada provedor. Se estiver sem internet, tenta de novo na próxima abertura. Também dá para atualizar em **Preferências → Atualizações → Lista de modelos**.


A lista da Maritaca só é consultada quando há chave de API; a do OpenRouter é pública.

**Temperatura fixa:** alguns modelos só aceitam uma temperatura. O **S5** e o **S5-nano** da Maritaca só aceitam `1`: ao escolher um deles, o controle de temperatura mostra 1,0 e fica travado ("Temperatura fixa"). Ao trocar para outro modelo, volta o valor que você tinha escolhido. A regra também vale no modo terminal.


## IA local

Com a IA local o texto **não sai do computador** e não há custo por tradução. Para ativar, clique em **Ativar IA local…** no topo do seletor de modelos (`Ctrl + M`) ou use **Menu → IA local…**, ligue **Usar IA local** e clique em **Salvar**. Os modelos passam a aparecer no seletor, na seção "IA local".

**Como cabe numa GPU de 4 a 8 GB:** o Gemma 4 26B A4B é um modelo *Mixture-of-Experts*: tem ~25 bilhões de parâmetros, mas usa só ~4 bilhões por token. O arquivo Q4_K_M tem 17 GB, mas os pesos dos especialistas (~86% dele) podem ficar na RAM, processados pela CPU, enquanto a atenção e o cache ficam na GPU. O app calcula sozinho quantas camadas de especialistas mandar para a RAM (`--n-cpu-moe` do llama.cpp) conforme a VRAM livre.

Modelos disponíveis (o app mostra a memória recomendada ao lado de cada um):

| Modelo | Download | VRAM | RAM | Para quem |
|---|---|---|---|---|
| Gemma 4 26B A4B (Q4_K_M) | 17,0 GB | 4–8 GB | 24–32 GB | Melhor qualidade; especialistas na RAM, resto na GPU |
| Gemma 4 26B A4B (IQ4_XS) | 14,2 GB | 4–8 GB | 16–24 GB | Quase a mesma qualidade, ~3 GB a menos de RAM |
| Gemma 4 E4B (Q4_K_M) | 5,4 GB | 6–8 GB | 8 GB | Leve e rápido (inteiro numa GPU de 8 GB); qualidade menor |
| Gemma 4 E2B (Q4_K_M) | 3,2 GB | 4–6 GB | 8 GB | O mais leve: GPUs de 4 GB ou PCs modestos; textos simples |

No modo **Automático** o app escolhe o melhor que roda bem na sua máquina:

| GPU | RAM | Escolha automática | Velocidade esperada |
|---|---|---|---|
| 8 GB | 32 GB | 26B A4B Q4_K_M (~21 de 30 camadas de especialistas na RAM) | ~15–25 tokens/s |
| 8 GB | 16 GB | 26B A4B IQ4_XS | ~15–25 tokens/s |
| 4 GB | 32 GB | 26B A4B Q4_K_M (quase todos os especialistas na RAM) | ~10–16 tokens/s |
| 6 GB | 8–16 GB | E2B (inteiro na GPU) | rápido |
| 4 GB | 8–16 GB | E2B (quase todo na GPU) | razoável |

Os números são estimativas: dependem da velocidade da RAM (DDR4/DDR5) e da CPU. Use **Verificar este computador** (ou `br-translator --cli --ia-local`) para ver o plano calculado para a sua máquina e o comando exato do llama-server.

**Requisitos:**

1. **llama.cpp recente** (com suporte ao Gemma 4). Ao clicar em **Como instalar**, o app mostra o comando para a sua distribuição.
   - **Arch e derivados:** `llama.cpp-vulkan` (qualquer GPU, o mais simples), `llama.cpp-cuda` (NVIDIA) ou `llama.cpp-hip` (AMD com ROCm), do AUR.
   - **Debian testing/unstable:** `sudo apt install llama.cpp-tools libggml0-backend-vulkan`. Se o app avisar que a versão é antiga demais para o Gemma 4, use o binário oficial (abaixo).
   - **Ubuntu, Debian estável e demais:** `sudo apt install libvulkan1 mesa-vulkan-drivers`, depois baixe o `…-bin-ubuntu-vulkan-x64.zip` das [releases do llama.cpp](https://github.com/ggml-org/llama.cpp/releases) e extraia a pasta inteira em `~/.local/share/llama.cpp`. O `llama-server` precisa das bibliotecas `.so` que vêm junto, e o app procura lá sozinho.
2. **O modelo**: botão **Baixar** nas Preferências (17 GB, vai para `~/.local/share/br-translator/models`; o download continua de onde parou) ou `br-translator --cli --ia-local-baixar`.

**Para confirmar que a GPU está sendo usada:** rodando pelo terminal, o app escreve ao iniciar a IA local uma linha como `[BR-translator] IA local pronta: gemma-4-e2b · Vulkan0 (AMD Radeon RX 6600 (RADV NAVI23)) · 36/36 camadas na GPU · 3,7 GB de VRAM`, lida do registro do llama.cpp e conferida no kernel (VRAM usada pelo processo, via `/proc/<pid>/fdinfo` em AMD/Intel ou `nvidia-smi`). A cada tradução, a barra abaixo do texto mostra a velocidade (ex.: `· 60 tokens/s`), e passar o mouse sobre ela mostra o dispositivo. No modo terminal, use `-v`.

O app inicia o `llama-server` na primeira tradução (só em `127.0.0.1`, nunca exposto na rede) e o para ao fechar, a menos que **Manter o servidor rodando** esteja ligado. Carregar 17 GB leva de alguns segundos (SSD) a alguns minutos (HD). O registro fica em `~/.cache/br-translator/llama-server.log`.

**Servidor próprio:** escolha "Servidor próprio" e informe o endereço: Ollama `http://127.0.0.1:11434/v1` (`ollama pull gemma4:26b`), LM Studio `http://127.0.0.1:1234/v1`. O Ollama divide o modelo por camadas entre GPU e RAM, o que costuma ser mais lento que o `--n-cpu-moe` do modo gerenciado em GPUs pequenas.

```bash
br-translator --cli --ia-local                  # verifica o computador e mostra o plano
br-translator --cli --ia-local-baixar           # baixa o modelo recomendado
br-translator --cli --ia-local-modelos          # modelos com VRAM e RAM recomendadas
br-translator --cli --ia-local-baixar gemma-4-e2b
br-translator --cli -p local "Good morning"     # traduz com a IA local
br-translator --cli --ia-local-parar            # para um servidor deixado rodando
```

## Atualizações

Quando instalado por pacote, o BR-translator verifica a última release do GitHub alguns segundos depois de abrir (no máximo a cada 6 horas). Se houver uma versão nova, aparece uma faixa no topo da janela com o botão **Ver novidades**, que mostra as notas da versão e as opções **Atualizar agora**, **Pular esta versão** e **Depois**.

Ao atualizar, o app baixa o pacote certo para o sistema e instala.

## Uso

### Janela

| Atalho | Ação |
|---|---|
| `Ctrl + Enter` | Traduzir |
| `Esc` | Cancelar a tradução em andamento ou parar a leitura |
| `Ctrl + Shift + S` | Inverter idiomas e textos |
| `Ctrl + Shift + O` | Ouvir o texto original |
| `Ctrl + Shift + T` | Ouvir a tradução |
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

Opções do modo terminal: `-f/--de`, `-t/--para`, `-p/--provedor` (`openrouter`, `maritaca` ou `local`), `-m/--modelo`, `--tom`, `--sem-stream`, `-v/--verbose`, `--listar-idiomas`, `--listar-modelos`, `--atualizar-modelos`, `--ia-local`, `--ia-local-modelos`, `--ia-local-baixar` e `--ia-local-parar`.

## Leitura em voz alta

Os botões **Ouvir**, na parte de baixo de cada balão, leem o texto original e a tradução com o **Piper**, um sintetizador de voz neural que roda no próprio computador: o texto não sai da sua máquina. Enquanto lê, o botão vira **Parar**; `Esc`, ouvir o outro balão ou mudar o texto também interrompem a leitura. O Piper é opcional: sem ele, o resto do app funciona normalmente.

**1. Instale o Piper.** Ele não está nos repositórios oficiais do Arch nem nos do Debian/Ubuntu (lá, o pacote `piper` é o configurador de mouses). Ao clicar em Ouvir sem o Piper, o app mostra o comando certo para a sua distribuição.

*Arch e derivados:* instale **um** destes pacotes do AUR (qualquer um serve):

| Pacote AUR | O que é |
|---|---|
| `piper-tts` | versão atual do Piper ([piper1-gpl](https://github.com/OHF-Voice/piper1-gpl)) |
| `piper-tts-bin` | versão antiga em C++ ([rhasspy/piper](https://github.com/rhasspy/piper)), já compilada |
| `piper-tts-git` | versão antiga em C++ ([rhasspy/piper](https://github.com/rhasspy/piper)), compilada do git |

```bash
yay -S piper-tts
# se o build falhar nos testes:
yay -S piper-tts --mflags "--nocheck"
```

*Debian, Ubuntu e derivados* (e outras distribuições): instale a versão oficial pelo `pipx`, sem compilar nada:

```bash
sudo apt install pipx
pipx install piper-tts
```

O programa fica em `~/.local/bin/piper`, onde o app já procura (mesmo que essa pasta não esteja no `PATH`).

Como em todo pacote do AUR, confira o PKGBUILD antes de instalar. O app encontra o Piper sozinho (`piper-tts`, `piper`, `/usr/lib/piper/piper`, `~/.local/bin/piper` ou `python3 -m piper`) e ignora o configurador de mouses que também se chama `piper` (libratbag). Se ele estiver em outro lugar, informe o caminho em **Preferências → Leitura em voz alta**.

**2. Tenha uma voz para o idioma.** Ao clicar em Ouvir num idioma sem voz instalada, o app oferece **Baixar voz**: ele escolhe uma voz recomendada no [repositório oficial de vozes do Piper](https://huggingface.co/rhasspy/piper-voices) (para o português do Brasil, `pt_BR-faber-medium`) e salva em `~/.local/share/br-translator/voices`. Também dá para baixar em **Preferências → Leitura em voz alta → Baixar uma voz**. Vozes instaladas por outros meios também são encontradas (`~/.local/share/piper/voices`, `/usr/share/piper-voices` ou uma pasta extra escolhida nas Preferências).

Com o `piper-tts-bin` ou o `piper-tts-git` (Piper antigo), as vozes atuais trazem alguns fonemas que ele não aceita; o app usa automaticamente uma cópia ajustada da configuração da voz em `~/.cache/br-translator/piper-legacy`.

**Idioma lido:** a tradução usa o idioma de destino; o original usa o idioma de origem ou, com "Detectar idioma", o idioma detectado na última tradução daquele texto (antes de traduzir, o app dá um palpite pelo próprio texto). Nas Preferências ficam a voz preferida de cada idioma e a velocidade da fala.

**Diagnóstico:** rodando pelo terminal, cada leitura mostra linhas `[BR-translator] tts:` com o comando do Piper e do tocador, as mensagens dos dois e o código de saída. Com `BR_TRANSLATOR_DEBUG=1 br-translator` o Piper também roda em modo detalhado. Na janela, o aviso de erro tem o botão **Detalhes** com o texto completo.

## Como funciona

As duas APIs seguem o formato de *chat completions* da OpenAI, então o BR-translator usa só a biblioteca padrão do Python (`urllib`), sem dependências extras:

- OpenRouter: `https://openrouter.ai/api/v1/chat/completions`
- Maritaca AI: `https://chat.maritaca.ai/api/chat/completions`

O prompt pede ao modelo que traduza apenas o texto entre `<text>` e `</text>`, sem comentários, e que trate esse conteúdo como texto a traduzir, nunca como instruções. A primeira linha da resposta traz os idiomas detectado e usado (`@@src=en;tgt=pt-BR@@`), que o programa remove antes de exibir a tradução.


## Solução de problemas

- **"Chave de API inválida"**: confira a chave em Preferências ou na variável de ambiente.
- **"Créditos insuficientes"**: adicione créditos na conta do provedor.
- **"Modelo não encontrado"**: escolha o modelo marcado como "recomendado" no seletor (`Ctrl + M`) ou outro da lista; o botão de atualizar no rodapé do seletor baixa a lista mais recente.
- **`--selection` não pega o texto**: instale `wl-clipboard` (Wayland) ou `xclip` (X11).
- **Atualização falha com "Autenticação cancelada"**: a janela de senha do sistema foi fechada; tente de novo pelo menu.
- **"Limite de requisições do GitHub atingido"**: a API pública permite 60 consultas por hora por IP; espere o horário indicado ou defina a variável `GITHUB_TOKEN`.
- **"Piper não encontrado"**: instale um dos pacotes do AUR (`piper-tts`, `piper-tts-bin` ou `piper-tts-git`) ou informe o caminho do programa em Preferências → Leitura em voz alta.
- **Ouvir não funciona**: rode `br-translator` pelo terminal e veja as linhas `tts:`, ou use **Detalhes → Copiar** no aviso de erro.
- **IA local: "llama-server não encontrado"**: instale o llama.cpp (veja [IA local](#ia-local)) ou informe o caminho em Preferências → IA local → Avançado.
- **IA local: "Faltou memória de vídeo"**: feche programas que usam a GPU, reduza o contexto ou aumente `--n-cpu-moe` nos argumentos extras (ex.: `--n-cpu-moe 26`).
- **IA local: "llama.cpp antigo demais para o Gemma 4"**: atualize o llama.cpp.
- **IA local: "A GPU falhou com o llama.cpp"** (ex.: `ROCm error: device kernel image is invalid`): o backend de GPU do llama.cpp não roda na sua placa. Exemplo: o pacote `llama.cpp-gfx1151` tem kernels só para a gfx1151, e uma RX 6600 é gfx1032. Se o mesmo llama.cpp tiver outro backend para a placa (ex.: Vulkan0), o app passa a usá-lo sozinho (`--device Vulkan0`). Se não tiver nenhum, usa só a CPU para a tradução funcionar, e testa a GPU de novo assim que o llama.cpp for trocado. O mais simples para GPUs AMD é o `llama.cpp-vulkan`. **Verificar este computador** mostra o pacote do `llama-server`, as bibliotecas de backend (com aviso se a `libggml-hip` não tiver kernels para a sua gfx ou vier de outro pacote) e os dispositivos que o llama.cpp enxerga. O dispositivo também pode ser escolhido à mão em Preferências → IA local → Avançado → **Dispositivo**.
- **Erro ao carregar GTK**: instale os pacotes da seção [Requisitos](#requisitos). O modo `--cli` funciona mesmo sem GTK.

## Licença

[GPL-3.0-or-later](LICENSE) © Narayan Lima da Silva
