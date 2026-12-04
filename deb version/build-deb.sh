#!/bin/sh
# build-deb.sh — gera o .deb do BR-translator.
#
# Uso:
#   sh build-deb.sh [PASTA]
#
#   PASTA é onde está a pasta usr/ do app. Padrão: a pasta atual; se ela não
#   tiver usr/, usa a raiz do repositório (este script fica em "deb version/").
#   Então dá para rodar direto do repositório:
#       sh "deb version/build-deb.sh"
#   ou, como antes, numa pasta de empacotamento com usr/ copiada:
#       cd ~/Github/BR-translator-deb && sh build-deb.sh
#
# O pacote é montado numa cópia temporária de usr/: a pasta de origem (e o
# repositório) não é alterada — nem permissões, nem version.txt, nem caches.
# O .deb sai na pasta atual.
#
# Requisito: fpm  →  sudo gem install fpm
#
# A versão vem do VERSION em usr/share/br-translator/core/translator.py (o
# mesmo que o PKGBUILD usa): não há número para alterar aqui.

set -eu

PKGNAME="br-translator"
APP_REL="usr/share/br-translator"
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
OUT_DIR=$(pwd)

die() {
    echo "build-deb: $*" >&2
    exit 1
}

# ── 0. Origem ────────────────────────────────────────────────────────────────
if [ $# -ge 1 ]; then
    SRC=$1
elif [ -f "./$APP_REL/main.py" ]; then
    SRC=.
elif [ -f "$SCRIPT_DIR/../$APP_REL/main.py" ]; then
    SRC="$SCRIPT_DIR/.."
else
    die "não achei $APP_REL/main.py. Rode na pasta que contém usr/ ou informe-a: sh build-deb.sh PASTA"
fi
SRC=$(cd "$SRC" && pwd)
[ -f "$SRC/$APP_REL/main.py" ] || die "$SRC não tem $APP_REL/main.py"
[ -f "$SRC/usr/bin/br-translator" ] || die "$SRC não tem usr/bin/br-translator"

# Scripts do dpkg: ao lado deste script ou na pasta atual.
find_script() {
    if [ -f "$SCRIPT_DIR/$1" ]; then
        echo "$SCRIPT_DIR/$1"
    elif [ -f "./$1" ]; then
        echo "$(pwd)/$1"
    fi
}
AFTER_INSTALL=$(find_script after-install.sh)
[ -n "$AFTER_INSTALL" ] || die "after-install.sh não encontrado (nem em $SCRIPT_DIR nem na pasta atual)"
# after-remove.sh é opcional: sem ele, o pacote só não limpa caches deixados
# por uma execução como root.
AFTER_REMOVE=$(find_script after-remove.sh)
set -- --after-install "$AFTER_INSTALL"
if [ -n "$AFTER_REMOVE" ]; then
    set -- "$@" --after-remove "$AFTER_REMOVE"
else
    echo "build-deb: aviso: after-remove.sh não encontrado; o pacote sai sem ele" >&2
fi

command -v fpm >/dev/null 2>&1 || die "fpm não encontrado. Instale com: sudo gem install fpm"
command -v python3 >/dev/null 2>&1 || die "python3 é necessário para conferir os arquivos"

VERSION=$(sed -n 's/^VERSION = "\([^"]*\)".*/\1/p' "$SRC/$APP_REL/core/translator.py")
case "$VERSION" in
    "" | *[!0-9A-Za-z.+~]*)
        echo "VERSION inválido ou não encontrado em $APP_REL/core/translator.py: '$VERSION'" >&2
        echo "Use só números, letras, pontos, + ou ~ (ex.: 1.0.0); sem hífen." >&2
        exit 1
        ;;
esac

# O lançador precisa ser o script completo (não o arquivo vazio do template).
grep -q 'main.py' "$SRC/usr/bin/br-translator" \
    || die "usr/bin/br-translator não chama o main.py: copie o lançador completo do repositório."

# ── 1. Cópia temporária de usr/ ─────────────────────────────────────────────
STAGE=$(mktemp -d "${TMPDIR:-/tmp}/br-translator-deb.XXXXXX")
trap 'rm -rf "$STAGE"' EXIT INT TERM
cp -a "$SRC/usr" "$STAGE/usr"
APP_DIR="$STAGE/$APP_REL"

# Nada de caches de bytecode, versões antigas do version.txt ou sobras de
# editores/downloads no pacote.
find "$STAGE/usr" -type d -name '__pycache__' -exec rm -rf {} + 2>/dev/null || true
find "$STAGE/usr" -type f \( -name '*.pyc' -o -name '*.pyo' -o -name '*~' \
    -o -name '*.orig' -o -name '*.rej' -o -name '*.part' \) -delete 2>/dev/null || true

# ── 2. Conferências do conteúdo ──────────────────────────────────────────────
# 2a. Todos os arquivos que o main.py exige (lista _REQUIRED) estão presentes.
#     Pega, por exemplo, uma pasta de empacotamento sem os arquivos novos da
#     IA local (core/local_llm.py, ui/local_ai.py).
python3 - "$APP_DIR" <<'EOF' || die "arquivos do app ausentes (veja acima)"
import ast, os, sys
app = sys.argv[1]
tree = ast.parse(open(os.path.join(app, "main.py"), encoding="utf-8").read())
required = []
for node in ast.walk(tree):
    if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "_REQUIRED" for t in node.targets):
        required = [e.value for e in node.value.elts]
missing = [f for f in required if not os.path.isfile(os.path.join(app, f))]
if not required:
    sys.exit("main.py sem a lista _REQUIRED")
for f in missing:
    print(f"  falta: {f}", file=sys.stderr)
sys.exit(1 if missing else 0)
EOF

# 2b. Todo .py compila (sem gravar bytecode) e o models.json é JSON válido.
python3 - "$APP_DIR" <<'EOF' || die "erro de sintaxe ou JSON inválido (veja acima)"
import json, os, sys
app, bad = sys.argv[1], 0
for root, _dirs, files in os.walk(app):
    for name in files:
        path = os.path.join(root, name)
        if name.endswith(".py"):
            try:
                compile(open(path, encoding="utf-8").read(), path, "exec")
            except SyntaxError as exc:
                print(f"  {exc}", file=sys.stderr)
                bad = 1
        elif name.endswith(".json"):
            try:
                json.load(open(path, encoding="utf-8"))
            except ValueError as exc:
                print(f"  {path}: {exc}", file=sys.stderr)
                bad = 1
sys.exit(bad)
EOF

# 2c. O lançador (bash) não tem erro de sintaxe.
if command -v bash >/dev/null 2>&1; then
    bash -n "$STAGE/usr/bin/br-translator" || die "usr/bin/br-translator com erro de sintaxe"
fi

# ── 3. version.txt e permissões (só na cópia) ───────────────────────────────
# A versão no version.txt é lida pelo atualizador do app e precisa bater com o
# nome do .deb publicado na release: br-translator_<versão>_all.deb
echo "${VERSION}" > "$APP_DIR/version.txt"

# Pastas 755 e arquivos 644; depois repõe +x nos executáveis.
find "$STAGE/usr" -type d -exec chmod 755 {} +
find "$STAGE/usr" -type f -exec chmod 644 {} +
chmod 755 "$STAGE/usr/bin/br-translator" "$APP_DIR/main.py"

# ── 4. Remove .deb anterior ──────────────────────────────────────────────────
DEB="${OUT_DIR}/${PKGNAME}_${VERSION}_all.deb"
rm -f "$DEB"

# ── 5. Empacota ──────────────────────────────────────────────────────────────
#    -C "$STAGE"  a raiz do pacote é a cópia temporária; usr/ é o único caminho
#    libadwaita >= 1.4: Debian 13+ / Ubuntu 24.04+
#
#    Leitura em voz alta (opcional): o Piper NÃO está nos repositórios do
#    Debian/Ubuntu (lá "piper" é o configurador de mouses). O usuário instala
#    com "pipx install piper-tts" (o app mostra o comando); por isso o pipx vai
#    em Suggests, e um tocador de áudio (paplay, pw-cat ou aplay) em Recommends.
#
#    IA local (opcional): o app usa o llama-server do llama.cpp. No Debian
#    testing/unstable ele vem no llama.cpp-tools e o backend Vulkan no
#    libggml0-backend-vulkan (libggml-vulkan em versões antigas); no Ubuntu e
#    no Debian estável, o usuário baixa o binário oficial "ubuntu-vulkan" das
#    releases do llama.cpp, que precisa do carregador Vulkan (libvulkan1) e do
#    driver Vulkan da GPU (mesa-vulkan-drivers para AMD/Intel). Tudo em
#    Suggests: o app funciona sem IA local, e as versões dos repositórios
#    podem ser antigas demais para o Gemma 4 (o app avisa).
#    O stdbuf usado para ler o registro do llama-server vem no coreutils
#    (pacote essencial), então não precisa constar.
fpm -s dir -t deb \
    -n "$PKGNAME" \
    -v "$VERSION" \
    -a all \
    -C "$STAGE" \
    -p "$DEB" \
    --description "Tradutor com IA para o português e do português para outros idiomas (GTK4/Adwaita)
Usa modelos de IA do OpenRouter ou da Maritaca AI (Sabiá), ou uma IA local
(Gemma 4 pelo llama.cpp, ou Ollama/LM Studio) que traduz sem internet e sem
enviar o texto para fora do computador." \
    --url "https://github.com/narayanls/BR-translator" \
    --maintainer "Narayan Lima da Silva <narayan.song@gmail.com>" \
    --license "GPL-3.0-or-later" \
    --category "utils" \
    --no-auto-depends \
    "$@" \
    --depends "python3" \
    --depends "python3-gi" \
    --depends "libgtk-4-1" \
    --depends "gir1.2-gtk-4.0" \
    --depends "libadwaita-1-0 (>= 1.4)" \
    --depends "gir1.2-adw-1 (>= 1.4)" \
    --deb-recommends "wl-clipboard | xclip | xsel" \
    --deb-recommends "pkexec | policykit-1" \
    --deb-recommends "libnotify-bin" \
    --deb-recommends "pulseaudio-utils | pipewire-bin | alsa-utils" \
    --deb-suggests "pipx" \
    --deb-suggests "llama.cpp-tools" \
    --deb-suggests "libggml0-backend-vulkan | libggml-vulkan" \
    --deb-suggests "libvulkan1" \
    --deb-suggests "mesa-vulkan-drivers" \
    usr/

echo
echo "Gerado: ${DEB}"
echo "Instale: sudo apt install ./$(basename "$DEB")"
