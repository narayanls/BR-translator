# -*- coding: utf-8 -*-
"""
Interface gráfica do BR-translator (GTK 4 + libadwaita).

    window.py          janela principal (tradução, histórico, atalhos)
    preferences.py     diálogo de Preferências
    updates.py         banner e diálogos de atualização do app
    model_updates.py   atualização diária da lista de modelos e avisos
    model_selector.py  seletor de modelo do cabeçalho (os dois provedores)
    speech.py          botões "Ouvir" (leitura em voz alta com o Piper)
    utils.py           CSS, constantes e funções auxiliares de widgets

Licença: GPL-3.0-or-later
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from .window import TranslatorWindow  # noqa: E402

__all__ = ["TranslatorWindow"]
