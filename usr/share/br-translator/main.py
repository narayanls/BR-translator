#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BR-translator — tradutor com IA focado no português.

Ponto de entrada: só cuida da abertura do app (linha de comando, instância
única, ícones, CSS e criação da janela). A interface fica em ui/ e a lógica
de tradução em core/.

Uso:
    br-translator                      abre a janela
    br-translator --text "Hello"       abre a janela já traduzindo o texto
    br-translator --cli -t en "Olá"    traduz no terminal (não precisa de GTK)
    br-translator --cli --ia-local     verifica se o computador roda a IA local

Licença: GPL-3.0-or-later
"""

import os
import sys
import traceback

APP_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP_DIR)

# Arquivos que precisam estar ao lado do main.py.
_REQUIRED = [
    "core/__init__.py", "core/translator.py", "core/models.py",
    "core/secret_store.py", "core/updater.py", "core/local_llm.py",
    "ui/__init__.py", "ui/window.py", "ui/preferences.py", "ui/updates.py",
    "ui/model_updates.py", "ui/model_selector.py", "ui/utils.py", "ui/local_ai.py",
    "ui/compositor.py", "ui/debug.py",
]
_missing = [f for f in _REQUIRED if not os.path.isfile(os.path.join(APP_DIR, f))]
if _missing:
    sys.stderr.write(
        "BR-translator: arquivos ausentes em " + APP_DIR + ":\n"
        + "".join(f"  - {f}\n" for f in _missing)
        + "Copie-os do repositório para essa pasta.\n")
    sys.exit(1)

import core  # noqa: E402

# O modo terminal é tratado antes de importar o GTK, para funcionar até em
# sessões sem interface gráfica (SSH, TTY, scripts).
if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--cli":
        sys.exit(core.cli_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] in ("--version", "-V"):
        print(f"{core.APP_NAME} {core.VERSION}")
        sys.exit(0)
    # --debug (ou BR_TRANSLATOR_DEBUG=1): relatório de transparência no
    # terminal (ui/debug.py). Ligado antes do GTK para valer desde o início.
    if "--debug" in sys.argv[1:]:
        os.environ["BR_TRANSLATOR_DEBUG"] = "1"

try:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402
except (ImportError, ValueError) as _exc:
    sys.stderr.write(
        f"{core.APP_NAME}: não foi possível carregar GTK 4/libadwaita ({_exc}).\n"
        "Instale: python-gobject, gtk4 e libadwaita (Arch/BigLinux) ou\n"
        "python3-gi, gir1.2-gtk-4.0 e gir1.2-adw-1 (Debian/Ubuntu).\n"
        "Para usar só no terminal: br-translator --cli \"texto\"\n")
    sys.exit(1)

from core import updater  # noqa: E402
from ui import TranslatorWindow  # noqa: E402
from ui import compositor, debug  # noqa: E402
from ui.utils import OPACITY_MAX, load_css, normalize_opacity  # noqa: E402

# Ícones do próprio app: em /usr/share/icons depois de instalado, ou ../icons ao
# rodar direto do repositório (usr/share/br-translator -> usr/share/icons).
LOCAL_ICONS = os.path.normpath(os.path.join(APP_DIR, "..", "icons"))


class BRTranslatorApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=core.APP_ID,
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.main_path = os.path.abspath(__file__)
        self.config = core.Config()
        self.history = core.History(limit=int(self.config.get("history_limit", 200)))
        opt = GLib.OptionFlags.NONE
        self.add_main_option("text", 0, opt, GLib.OptionArg.STRING,
                             "Texto a traduzir ao abrir", "TEXTO")
        self.add_main_option("source", 0, opt, GLib.OptionArg.STRING,
                             "Idioma de origem (auto, en, pt-BR…)", "IDIOMA")
        self.add_main_option("target", 0, opt, GLib.OptionArg.STRING,
                             "Idioma de destino (pt-BR, en, es…)", "IDIOMA")
        self.add_main_option("debug", 0, opt, GLib.OptionArg.NONE,
                             "Mostra no terminal o diagnóstico da transparência", None)

    def do_startup(self):
        Adw.Application.do_startup(self)
        GLib.set_application_name(core.APP_NAME)

        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        if os.path.isdir(LOCAL_ICONS) and LOCAL_ICONS not in theme.get_search_path():
            theme.add_search_path(LOCAL_ICONS)
        Gtk.Window.set_default_icon_name(core.APP_ID)
        load_css()

        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: self.quit())
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Control>q"])

    def do_activate(self):
        win = self.props.active_window
        if win is None:
            # Uma linha só: diz qual cópia do app está rodando (pacote ou
            # código-fonte) e como está a IA local.
            local = ("ativada" if self.config.get("local_enabled")
                     else "desativada (Menu → IA local…)")
            print(f"[{core.APP_NAME}] {core.VERSION} · {APP_DIR} · IA local: {local}",
                  flush=True)
            debug.report_environment(self.config)
            try:
                win = TranslatorWindow(self)
            except Exception:  # noqa: BLE001
                self._fatal_startup_error()
                return
            self._warn_niri_transparency(win)
            debug.watch_window(win)
        win.present()

    def _warn_niri_transparency(self, win):
        """No Niri, sem a regra draw-border-with-background false, o fundo
        translúcido aparece cinza (ver ui/compositor.py). Avisa uma vez."""
        percent = normalize_opacity(self.config.get("window_opacity"))
        if percent >= OPACITY_MAX and not debug.enabled():
            return
        try:
            niri = compositor.is_niri()
            state = compositor.niri_rule_state() if niri else "-"
        except Exception as exc:  # noqa: BLE001 — aviso opcional, nunca impede a abertura
            print(f"[{core.APP_NAME}] transparência: erro ao verificar o compositor: {exc}",
                  flush=True)
            return
        # Uma linha sempre que há transparência: ajuda a relatar problemas.
        hint = "" if debug.enabled() else " (detalhes: br-translator --debug)"
        print(f"[{core.APP_NAME}] transparência: {percent}% · Niri: "
              f"{'sim, regra ' + state if niri else 'não'}{hint}", flush=True)
        if percent >= OPACITY_MAX or not niri or state == compositor.APPLIED:
            return
        win.toast("No Niri o fundo translúcido fica cinza sem um ajuste",
                  timeout=10, on_click=("Corrigir", win.show_preferences))

    def _fatal_startup_error(self):
        """A janela não pôde ser criada: mostra o erro e encerra.

        Sem isto o processo continuaria vivo e sem janela, e como o app é de
        instância única, todo `br-translator` seguinte só repassaria o pedido
        para esse processo e sairia em silêncio."""
        details = traceback.format_exc()
        sys.stderr.write(f"{core.APP_NAME}: erro ao abrir a janela:\n{details}")
        sys.stderr.flush()
        if not os.environ.get("BR_TRANSLATOR_NO_ERROR_DIALOG"):
            try:
                import subprocess
                last = details.strip().splitlines()[-1]
                subprocess.Popen(["notify-send", "-a", core.APP_NAME, "-i", core.APP_ID,
                                  f"{core.APP_NAME} não abriu", last],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                pass
        for win in list(self.get_windows()):
            win.destroy()
        self.quit()

    def do_command_line(self, command_line):
        """Recebe os argumentos da primeira execução ou de uma segunda chamada
        (instância única): o texto vai para a janela que já está aberta."""
        opts = command_line.get_options_dict().end().unpack()
        args = [a for a in command_line.get_arguments()[1:] if a]
        self.activate()
        win = self.props.active_window
        if win is None:  # a janela não abriu (erro já mostrado)
            return 1
        source = core.normalize_lang(opts.get("source"))
        target = core.normalize_lang(opts.get("target"))
        if source or target:
            win.set_languages(source, target if target != core.AUTO else None)
        text = (opts.get("text") or " ".join(args)).strip()
        if text:
            win.set_input_text(text, translate=True)
        return 0


    def restart(self):
        """Reabre o app (depois de uma atualização) substituindo este processo."""
        cmd = updater.restart_command(self.main_path)
        if not cmd:
            self.quit()
            return
        win = self.props.active_window
        if win:
            win.save_state()
        self.config.save()
        sys.stdout.flush()
        sys.stderr.flush()
        os.execv(cmd[0], cmd)


def main() -> int:
    app = BRTranslatorApp()
    try:
        app.register(None)  # descobre já se outra instância está aberta
        remote = app.get_is_remote()
    except GLib.Error:
        remote = False
    status = app.run(sys.argv)
    if remote and debug.enabled():
        sys.stderr.write(
            f"[{core.APP_NAME} debug] Outra instância já estava aberta, então ESTA cópia "
            f"({APP_DIR}) não abriu janela e o diagnóstico não roda.\n"
            "Feche todas e tente de novo: pkill -f br-translator/main.py\n")
    elif remote and sys.stderr.isatty():
        # Só repassou o pedido para uma instância que já estava aberta.
        sys.stderr.write(
            f"{core.APP_NAME} já estava aberto: o pedido foi enviado para a janela existente.\n"
            "Se nenhuma janela apareceu, feche a instância antiga e abra de novo:\n"
            "  pkill -f br-translator/main.py && br-translator\n")
    return status


if __name__ == "__main__":
    sys.exit(main())
