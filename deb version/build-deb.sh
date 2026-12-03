#!/bin/sh
# build-deb.sh — gera o .deb do BR-translator.
# Rode na raiz da pasta de empacotamento (~/Github/BR-translator-deb/), que
# contém a pasta usr/ copiada do repositório, o after-install.sh e este script.
# Requisito: fpm  →  sudo gem install fpm
#
# A versão vem do VERSION em usr/share/br-translator/core/translator.py (o
# mesmo que o PKGBUILD usa): não há número para alterar aqui.

set -eu

PKGNAME="br-translator"
APP_DIR="usr/share/br-translator"

# ── 0. Conferências ─────────────────────────────────────────────────────────
if [ ! -f "$APP_DIR/main.py" ] || [ ! -f usr/bin/br-translator ]; then
    echo "Rode este script na pasta que contém usr/ (ex.: ~/Github/BR-translator-deb/)." >&2
    exit 1
fi
if ! command -v fpm >/dev/null 2>&1; then
    echo "fpm não encontrado. Instale com: sudo gem install fpm" >&2
    exit 1
fi

VERSION=$(sed -n 's/^VERSION = "\([^"]*\)".*/\1/p' "$APP_DIR/core/translator.py")
case "$VERSION" in
    "" | *[!0-9A-Za-z.+~]*)
        echo "VERSION inválido ou não encontrado em $APP_DIR/core/translator.py: '$VERSION'" >&2
        echo "Use só números, letras, pontos, + ou ~ (ex.: 1.0.0); sem hífen." >&2
        exit 1
        ;;
esac

# O lançador precisa ser o script completo (não o arquivo vazio do template).
if ! grep -q 'main.py' usr/bin/br-translator; then
    echo "usr/bin/br-translator não chama o main.py: copie o lançador completo do repositório." >&2
    exit 1
fi

# ── 1. Limpa caches de bytecode e garante permissões ────────────────────────
find usr -type d -name '__pycache__' -exec rm -rf {} + 2>/dev/null || true
find usr -type f -name '*.pyc'       -delete              2>/dev/null || true

# Grava a versão no version.txt para o atualizador do app. Ela precisa bater
# com o nome do .deb publicado na release: br-translator_<versão>_all.deb
echo "${VERSION}" > "$APP_DIR/version.txt"

# Pastas 755 e arquivos 644; depois repõe +x nos executáveis.
find usr -type d -exec chmod 755 {} +
find usr -type f -exec chmod 644 {} +
chmod 755 usr/bin/br-translator
chmod 755 "$APP_DIR/main.py"
chmod 755 after-install.sh

# ── 2. Remove .deb anterior ──────────────────────────────────────────────────
DEB="${PKGNAME}_${VERSION}_all.deb"
rm -f "$DEB"

# ── 3. Empacota — aponta direto para usr/ sem staging ───────────────────────
#    -C .   define o diretório raiz como o atual (~/Github/BR-translator-deb/)
#    usr/   é o único caminho incluído no pacote
#    libadwaita >= 1.4: Debian 13+ / Ubuntu 24.04+
#    Leitura em voz alta (opcional): o Piper NÃO está nos repositórios do
#    Debian/Ubuntu (lá "piper" é o configurador de mouses). O usuário instala
#    com "pipx install piper-tts" (o app mostra o comando); por isso o pipx vai
#    em Suggests, e um tocador de áudio (paplay, pw-cat ou aplay) em Recommends.
fpm -s dir -t deb \
    -n "$PKGNAME" \
    -v "$VERSION" \
    -a all \
    -C . \
    -p "$DEB" \
    --description "Tradutor com IA (OpenRouter e Maritaca AI) para o português e do português para outros idiomas (GTK4/Adwaita)" \
    --url "https://github.com/narayanls/BR-translator" \
    --maintainer "Narayan Lima da Silva <narayan.song@gmail.com>" \
    --license "GPL-3.0-or-later" \
    --category "utils" \
    --no-auto-depends \
    --after-install after-install.sh \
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
    usr/

echo
echo "Gerado: ${DEB}"
echo "Instale: sudo apt install ./${DEB}"
