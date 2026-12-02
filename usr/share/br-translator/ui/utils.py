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
.br-translate { padding-left: 32px; padding-right: 32px; }
"""


def load_css() -> None:
    """Aplica o CSS do app em toda a tela."""
    provider = Gtk.CssProvider()
    if hasattr(provider, "load_from_string"):  # GTK >= 4.12
        provider.load_from_string(CSS)
    else:
        provider.load_from_data(CSS, -1)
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
