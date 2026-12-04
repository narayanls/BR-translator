#!/bin/sh
# Executado pelo dpkg depois de remover o br-translator.
#
# O dpkg só apaga os arquivos que instalou. Se o app chegou a rodar como root
# (sudo), o Python deixou caches __pycache__ em /usr/share/br-translator, e a
# pasta ficaria para trás. Só na remoção de verdade (não numa atualização, em
# que o pacote novo já está no lugar).
#
# Os dados do usuário não são tocados: configuração (~/.config/br-translator),
# histórico, vozes e modelos da IA local (~/.local/share/br-translator, alguns
# com mais de 10 GB) e cache (~/.cache/br-translator).
case "$1" in
    remove|purge)
        if [ -d /usr/share/br-translator ]; then
            find /usr/share/br-translator -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
            find /usr/share/br-translator -depth -type d -empty -delete 2>/dev/null || true
        fi
        ;;
esac
exit 0
