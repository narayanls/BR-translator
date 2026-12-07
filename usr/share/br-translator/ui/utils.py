# -*- coding: utf-8 -*-
"""Constantes, CSS e funções auxiliares compartilhadas pela interface."""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gtk  # noqa: E402

import core  # noqa: E402

INVALID_POS = Gtk.INVALID_LIST_POSITION
SWAP_ICON = f"{core.APP_ID}-swap-symbolic"

CSS = """
.br-text, .br-text > text { background-color: transparent; }
.br-text { font-size: 1.12em; }
.br-placeholder { font-size: 1.12em; opacity: 0.5; }
.br-pane-toolbar { padding: 4px 6px 6px 10px; }
.br-status { font-size: 0.9em; }
.br-history-meta { font-size: 0.85em; }
.br-tag {
  font-size: 0.75em; font-weight: bold; padding: 0 7px; border-radius: 99px;
  background-color: alpha(@accent_bg_color, 0.15); color: @accent_color;
}
.br-controls { margin-top: 2px; }
/* Linha do botão "Mostrar Todos" no seletor de modelos: o destaque fica só
   no botão, não na linha inteira. */
.navigation-sidebar > row.br-show-all,
.navigation-sidebar > row.br-show-all:hover,
.navigation-sidebar > row.br-show-all:active,
.navigation-sidebar > row.br-show-all:selected { background-color: transparent; }
.br-show-all > button { color: @accent_color; padding-left: 6px; padding-right: 10px; }
.br-translate { padding-left: 32px; padding-right: 32px; }
"""


# -- transparência do fundo ----------------------------------------------------
OPACITY_MIN = 50   # abaixo disso a janela some no papel de parede
OPACITY_MAX = 100

# Só o fundo da janela principal (classe br-window) fica translúcido. Menus e
# popovers são superfícies próprias e diálogos têm fundo próprio.
#
# No Adwaita, balões e botões usam cores semitransparentes (um "véu" sobre o
# fundo), que deixariam o papel de parede aparecer:
# - balões (.br-pane): base sólida + cor do card por cima, no próprio widget;
# - seletores e botão de inverter (.br-solid): a cor opaca equivalente ao véu
#   do Adwaita (10%, 15% ao passar o mouse, 30% pressionado). Fica no próprio
#   botão, então o arredondamento é sempre o do tema, sem rebarbas nos cantos.
OPACITY_CSS = """
window.br-window.background { background-color: alpha(@window_bg_color, %(alpha).2f); }
window.br-window .card.br-pane {
  background-color: @window_bg_color;
  background-image: linear-gradient(@card_bg_color, @card_bg_color);
}
window.br-window dropdown.br-solid > button,
window.br-window button.br-solid {
  background-color: mix(@window_bg_color, @window_fg_color, 0.10);
}
window.br-window dropdown.br-solid > button:hover,
window.br-window button.br-solid:hover {
  background-color: mix(@window_bg_color, @window_fg_color, 0.15);
}
window.br-window dropdown.br-solid > button:active,
window.br-window dropdown.br-solid > button:checked,
window.br-window button.br-solid:active {
  background-color: mix(@window_bg_color, @window_fg_color, 0.30);
}
window.br-window banner { background-color: @window_bg_color; }
"""

_opacity_provider = None
_current_opacity = OPACITY_MAX

# O ~/.config/gtk-4.0/gtk.css (onde temas como o do Noctalia gravam as cores)
# entra com prioridade USER (800). No GTK a prioridade do provedor vence a
# especificidade do seletor: um simples `window { background-color: … }` lá
# anularia a transparência carregada com prioridade APPLICATION (600). Por
# isso o CSS de opacidade fica logo acima de USER. Ele só existe quando o
# usuário escolhe menos de 100%, então não atrapalha o tema no uso normal.
OPACITY_PRIORITY = Gtk.STYLE_PROVIDER_PRIORITY_USER + 1


def _load_css_string(provider: Gtk.CssProvider, css: str) -> None:
    if hasattr(provider, "load_from_string"):  # GTK >= 4.12
        provider.load_from_string(css)
    else:
        provider.load_from_data(css, -1)


def normalize_opacity(value) -> int:
    """Converte o valor salvo em porcentagem inteira entre 50 e 100."""
    try:
        value = int(round(float(value)))
    except (TypeError, ValueError):
        return OPACITY_MAX
    return max(OPACITY_MIN, min(OPACITY_MAX, value))


def apply_window_opacity(percent) -> None:
    """Aplica (ou remove, em 100%) a transparência do fundo da janela.
    Pode ser chamada várias vezes: usada também na pré-visualização."""
    global _opacity_provider, _current_opacity
    from . import debug

    first = _opacity_provider is None
    if first:
        _opacity_provider = Gtk.CssProvider()
        if debug.enabled():
            _opacity_provider.connect(
                "parsing-error", lambda _p, _s, err: debug.log(f"Erro no CSS de opacidade: "
                                                                f"{err.message}"))
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), _opacity_provider, OPACITY_PRIORITY)
    percent = normalize_opacity(percent)
    changed = first or percent != _current_opacity
    _current_opacity = percent
    css = "" if percent >= OPACITY_MAX else OPACITY_CSS % {"alpha": percent / 100}
    _load_css_string(_opacity_provider, css)
    if changed:
        debug.log(f"Opacidade aplicada: {percent}% (prioridade CSS {OPACITY_PRIORITY})"
                  + ("" if css else " — CSS de transparência removido"))
        if css:
            debug.log("Primeira regra: " + css.strip().splitlines()[0])
        debug.schedule_render_check()


def current_opacity() -> int:
    """Opacidade em vigor na janela (inclui a pré-visualização das Preferências)."""
    return _current_opacity


def load_css() -> None:
    """Aplica o CSS do app em toda a tela."""
    provider = Gtk.CssProvider()
    _load_css_string(provider, CSS)
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def buffer_text(buffer: Gtk.TextBuffer) -> str:
    start, end = buffer.get_bounds()
    return buffer.get_text(start, end, False)


def make_dropdown(labels, tooltip=None, searchable=False) -> Gtk.DropDown:
    dd = Gtk.DropDown.new_from_strings(labels)
    if tooltip:
        dd.set_tooltip_text(tooltip)
    if searchable:
        dd.set_expression(Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
        dd.set_enable_search(True)
        if hasattr(dd, "set_search_match_mode"):  # GTK >= 4.12
            dd.set_search_match_mode(Gtk.StringFilterMatchMode.SUBSTRING)
    return dd


def icon_button(icon, tooltip, callback=None, flat=True) -> Gtk.Button:
    btn = Gtk.Button(icon_name=icon, tooltip_text=tooltip, valign=Gtk.Align.CENTER)
    if flat:
        btn.add_css_class("flat")
    if callback:
        btn.connect("clicked", callback)
    return btn


def open_uri(parent, uri: str) -> None:
    if hasattr(Gtk, "UriLauncher"):  # GTK >= 4.10
        Gtk.UriLauncher.new(uri).launch(parent, None, None, None)
    else:
        Gtk.show_uri(parent, uri, Gdk.CURRENT_TIME)


def new_alert(parent, heading: str, body: str = ""):
    """Cria um diálogo de alerta: Adw.AlertDialog (libadwaita >= 1.5) ou
    Adw.MessageDialog nas versões anteriores. Mostre com present_alert()."""
    if hasattr(Adw, "AlertDialog"):
        return Adw.AlertDialog(heading=heading, body=body)
    return Adw.MessageDialog(transient_for=parent, heading=heading, body=body)


def present_alert(dialog, parent) -> None:
    if hasattr(Adw, "AlertDialog") and isinstance(dialog, Adw.AlertDialog):
        dialog.present(parent)
    else:
        dialog.present()


def show_message(parent, heading: str, body: str, markup=False) -> None:
    dialog = new_alert(parent, heading, body)
    dialog.set_body_use_markup(markup)
    dialog.add_response("close", "Fechar")
    present_alert(dialog, parent)
