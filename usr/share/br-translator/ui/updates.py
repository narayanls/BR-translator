# -*- coding: utf-8 -*-
"""
Atualizações na interface: verificação automática ao abrir, banner de
"nova versão", diálogo com as novidades e progresso do download/instalação.

A lógica (GitHub, download, pacman/apt/flatpak) fica em core/updater.py.
"""

import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

import core  # noqa: E402
from core import updater  # noqa: E402

from .utils import new_alert, open_uri, present_alert, show_message  # noqa: E402

# Verificação automática no máximo a cada 6 horas (a API do GitHub permite
# 60 requisições/hora por IP sem autenticação).
AUTO_CHECK_INTERVAL = 6 * 3600
MAX_NOTES = 4000


def _mb(n: int) -> str:
    return f"{n / 1_000_000:.1f}".replace(".", ",")


class UpdateManager:
    def __init__(self, window):
        self.win = window
        self.cfg = window.config
        self.checker = updater.UpdateChecker(core.VERSION)
        self._checking = False
        self._installing = False
        self._release = None
        self._local = None
        self._remote = None

    # -- verificação --------------------------------------------------------
    def auto_check(self):
        """Chamada ao abrir o app: silenciosa e respeitando as preferências."""
        if not self.cfg.get("check_updates", True):
            return
        if not self.checker.installed:
            return  # rodando do código-fonte: só pela verificação manual
        last = float(self.cfg.get("last_update_check") or 0)
        if time.time() - last < AUTO_CHECK_INTERVAL:
            return
        self.check(manual=False)

    def check(self, manual=True):
        if self._installing:
            if manual:
                self.win.toast("Uma atualização já está sendo instalada")
            return
        if self._checking:
            return
        if manual and self._release and self._remote:
            # Já sabemos da nova versão: mostra direto.
            self.show_release_dialog()
            return
        self._checking = True
        if manual:
            self.win.toast("Verificando atualizações…")

        self.checker.check_async(
            lambda rel, local, remote: GLib.idle_add(self._on_available, rel, local, remote, manual),
            lambda local: GLib.idle_add(self._on_no_update, local, manual),
            lambda msg: GLib.idle_add(self._on_error, msg, manual),
        )

    def _finish_check(self):
        self._checking = False
        self.cfg["last_update_check"] = time.time()
        self.cfg.save()

    def _on_available(self, release, local, remote, manual):
        self._finish_check()
        self._release, self._local, self._remote = release, local, remote
        if manual:
            self.show_release_dialog()
        elif remote != self.cfg.get("skipped_update"):
            self.win.show_update_banner(remote)
        return GLib.SOURCE_REMOVE

    def _on_no_update(self, local, manual):
        self._finish_check()
        if manual:
            self.win.toast(f"Você já está na versão mais recente ({local})")
        return GLib.SOURCE_REMOVE

    def _on_error(self, message, manual):
        self._checking = False  # não grava o horário: tenta de novo na próxima abertura
        if manual:  # a verificação automática falha em silêncio (o core já registra no log)
            show_message(self.win, "Não foi possível verificar atualizações", message)
        return GLib.SOURCE_REMOVE

    # -- diálogo com as novidades -------------------------------------------
    def show_release_dialog(self):
        release, remote = self._release, self._remote
        if not release:
            self.check(manual=True)
            return
        local = self._local or self.checker.local_version
        dialog = new_alert(self.win, f"Nova versão disponível: {remote}",
                           f"Você está usando a versão {local}.")

        notes = (release.get("body") or "").strip()
        if notes:
            if len(notes) > MAX_NOTES:
                notes = notes[:MAX_NOTES].rstrip() + "…"
            label = Gtk.Label(label=notes, wrap=True, xalign=0, yalign=0, selectable=True)
            label.add_css_class("body")
            scrolled = Gtk.ScrolledWindow(child=label, max_content_height=260,
                                          propagate_natural_height=True)
            scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            frame = Gtk.Frame(child=scrolled)
            frame.add_css_class("view")
            dialog.set_extra_child(frame)

        has_asset = bool(self.checker.find_asset_url(release))
        if self.checker.can_install and has_asset:
            dialog.add_response("later", "Depois")
            dialog.add_response("skip", "Pular esta versão")
            dialog.add_response("update", "Atualizar agora")
            dialog.set_response_appearance("update", Adw.ResponseAppearance.SUGGESTED)
            dialog.set_default_response("update")
        else:
            if not self.checker.installed:
                extra = ("O app está rodando do código-fonte: atualize com “git pull” "
                         "ou instale o pacote.")
            elif not self.checker.can_install:
                extra = "A atualização automática não é suportada neste sistema."
            else:
                extra = "Esta versão ainda não tem pacote para o seu sistema."
            dialog.set_body(f"Você está usando a versão {local}.\n{extra}")
            dialog.add_response("later", "Fechar")
            dialog.add_response("page", "Abrir página de downloads")
            dialog.set_response_appearance("page", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_close_response("later")
        dialog.connect("response", self._on_release_response)
        present_alert(dialog, self.win)

    def _on_release_response(self, _dialog, response):
        if response == "update":
            self.install()
        elif response == "skip":
            self.cfg["skipped_update"] = self._remote or ""
            self.cfg.save()
            self.win.hide_update_banner()
        elif response == "page":
            self._open_releases()

    def _open_releases(self):
        url = (self._release or {}).get("html_url") or updater.RELEASES_PAGE
        open_uri(self.win, url)

    # -- download e instalação ----------------------------------------------
    def install(self):
        if self._installing or not self._release:
            return
        self._installing = True
        self.win.hide_update_banner()

        dialog = new_alert(self.win, f"Atualizando o {core.APP_NAME}", "Preparando…")
        progress = Gtk.ProgressBar(show_text=True, margin_top=6)
        dialog.set_extra_child(progress)
        dialog.add_response("close", "Fechar")
        dialog.set_close_response("close")
        dialog.set_response_enabled("close", False)
        if hasattr(dialog, "set_can_close"):  # não fechar com Esc durante a instalação
            dialog.set_can_close(False)
        dialog.connect("response", self._on_install_response)
        present_alert(dialog, self.win)

        state = {"pulse": 0, "pct": -1}

        def start_pulse():
            if not state["pulse"]:
                progress.set_text("")
                state["pulse"] = GLib.timeout_add(120, lambda: (progress.pulse(), True)[1])

        def stop_pulse():
            if state["pulse"]:
                GLib.source_remove(state["pulse"])
                state["pulse"] = 0

        def ui_progress(done, total):
            if total:
                progress.set_fraction(done / total)
                progress.set_text(f"{_mb(done)} de {_mb(total)} MB")
            else:
                progress.pulse()
                progress.set_text(f"{_mb(done)} MB")
            return GLib.SOURCE_REMOVE

        def on_progress(done, total):
            pct = int(done * 100 / total) if total else done // 65536
            if pct != state["pct"]:
                state["pct"] = pct
                GLib.idle_add(ui_progress, done, total)

        def ui_status(text):
            dialog.set_body(text)
            if text.startswith("Instalando"):
                start_pulse()
            return GLib.SOURCE_REMOVE

        def ui_done(_path):
            stop_pulse()
            self._installing = False
            progress.set_fraction(1.0)
            progress.set_text("Concluído")
            dialog.set_heading("Atualização instalada")
            body = f"A versão {self._remote} foi instalada."
            restart = updater.restart_command(self.win.app.main_path)
            if restart:
                body += " Reinicie o app para usá-la."
                dialog.add_response("restart", "Reiniciar agora")
                dialog.set_response_appearance("restart", Adw.ResponseAppearance.SUGGESTED)
                dialog.set_default_response("restart")
            else:
                body += " Feche e abra o app novamente para usá-la."
            dialog.set_body(body)
            self._unlock(dialog)
            self.cfg["skipped_update"] = ""
            self.cfg.save()
            self._release = None
            return GLib.SOURCE_REMOVE

        def ui_error(message):
            stop_pulse()
            self._installing = False
            progress.set_visible(False)
            dialog.set_heading("A atualização falhou")
            dialog.set_body(message or "Erro desconhecido.")
            dialog.add_response("page", "Abrir página de downloads")
            self._unlock(dialog)
            return GLib.SOURCE_REMOVE

        self.checker.download_and_install(
            self._release,
            on_progress=on_progress,
            on_status=lambda t: GLib.idle_add(ui_status, t),
            on_done=lambda p: GLib.idle_add(ui_done, p),
            on_error=lambda m: GLib.idle_add(ui_error, m),
        )

    @staticmethod
    def _unlock(dialog):
        dialog.set_response_enabled("close", True)
        if hasattr(dialog, "set_can_close"):
            dialog.set_can_close(True)

    def _on_install_response(self, _dialog, response):
        if response == "restart":
            self.win.app.restart()
        elif response == "page":
            self._open_releases()
