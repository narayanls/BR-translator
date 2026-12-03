# -*- coding: utf-8 -*-
"""
Botões "Ouvir" dos balões de texto (leitura em voz alta com o Piper).

Um botão em cada balão, na barra de baixo: lê o texto original ou a tradução
na voz do idioma certo. Enquanto lê, o botão vira "Parar". Só uma leitura
acontece por vez: ouvir o outro balão interrompe a leitura atual, assim como
mudar o texto que está sendo lido ou apertar Esc.

Sem voz instalada para o idioma, o app oferece baixar uma do repositório
oficial do Piper (rhasspy/piper-voices) para ~/.local/share/br-translator/voices.

A síntese e o download ficam em core/tts.py, fora da thread da interface.
"""

import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

import core  # noqa: E402
from core import tts  # noqa: E402

from .utils import new_alert, open_uri, present_alert  # noqa: E402

ICON_LISTEN = "audio-volume-high-symbolic"
ICON_STOP = "media-playback-stop-symbolic"

PANES = {
    # balão: (dica do botão, ação, aviso quando vazio)
    "source": ("Ouvir o texto original (Ctrl+Shift+O)", "win.listen-source",
               "Não há texto para ouvir"),
    "target": ("Ouvir a tradução (Ctrl+Shift+T)", "win.listen-translation",
               "Não há tradução para ouvir"),
}


def format_mb(size: int) -> str:
    return f"{size / 1_000_000:.0f} MB" if size >= 1_000_000 else f"{max(size, 0) / 1000:.0f} kB"


def entry_label(entry: dict) -> str:
    name = str(entry.get("name") or entry.get("key") or "").replace("_", " ").title()
    quality = tts.QUALITY_LABELS.get(str(entry.get("quality") or ""), "")
    return f"{name} ({quality})" if quality else name


class SpeechController:
    """Estado da leitura em voz alta e botões "Ouvir" da janela principal."""

    def __init__(self, window):
        self.win = window
        self.cfg = window.config
        self.speaker = tts.Speaker()
        self.active = None       # "source", "target" ou None
        self._job = 0            # id da leitura atual (core.tts.Speaker)
        self._buttons = {}       # balão -> (Gtk.Button, Adw.ButtonContent)
        self._download = None    # _VoiceDownload em andamento

    # -- botões --------------------------------------------------------------
    def make_button(self, pane: str) -> Gtk.Button:
        tooltip, action, _empty = PANES[pane]
        content = Adw.ButtonContent(icon_name=ICON_LISTEN, label="Ouvir")
        btn = Gtk.Button(child=content, tooltip_text=tooltip, valign=Gtk.Align.CENTER)
        btn.add_css_class("flat")
        btn.add_css_class("br-listen")
        btn.set_action_name(action)
        self._buttons[pane] = (btn, content)
        return btn

    def _refresh(self):
        for pane, (btn, content) in self._buttons.items():
            speaking = pane == self.active
            content.set_icon_name(ICON_STOP if speaking else ICON_LISTEN)
            content.set_label("Parar" if speaking else "Ouvir")
            btn.set_tooltip_text("Parar a leitura (Esc)" if speaking else PANES[pane][0])
        self.win.update_cancel_action()

    # -- leitura -------------------------------------------------------------
    def toggle(self, pane: str):
        if self.active == pane:
            self.stop()
        else:
            self.speak(pane)

    def speak(self, pane: str):
        text, lang = self.win.speech_source(pane)
        if not text.strip():
            self.win.toast(PANES[pane][2])
            return
        voices = tts.list_voices(self.cfg.get("tts_voices_dir", ""))
        voice = tts.choose_voice(voices, lang, self.cfg.get("tts_voices"))
        if voice is None:
            self._offer_download(lang, pane)
            return
        self.speaker.stop()
        self.active = pane
        self._job = self.speaker.speak(
            text, voice,
            speed=self.cfg.get("tts_speed", tts.SPEED_DEFAULT),
            piper_path=self.cfg.get("tts_piper_path", ""),
            on_finished=lambda jid, err: GLib.idle_add(self._on_finished, jid, err))
        self._refresh()

    def stop(self):
        """Interrompe a leitura (se houver)."""
        if self.active is None and not self.speaker.busy:
            return
        self._job = 0  # o aviso de "terminou" da leitura interrompida é ignorado
        self.active = None
        self.speaker.stop()
        self._refresh()

    def stop_if_reading(self, pane: str):
        """O texto do balão mudou: a leitura dele não vale mais."""
        if self.active == pane:
            self.stop()

    def _on_finished(self, jid, error):
        if jid != self._job:
            return GLib.SOURCE_REMOVE
        self._job = 0
        self.active = None
        self._refresh()
        if error is not None:
            self._show_error(error)
        return GLib.SOURCE_REMOVE

    def _show_error(self, error: tts.TtsError):
        message = str(error)
        if getattr(error, "kind", "") == "piper":
            self.win.toast(message, timeout=10,
                           on_click=("Como instalar", lambda: open_uri(self.win, tts.HELP_URL)))
        else:
            self.win.toast(message, timeout=8)

    # -- vozes ---------------------------------------------------------------
    def _offer_download(self, lang: str, pane: str):
        name = core.lang_name(lang)
        self.win.toast(f"Nenhuma voz do Piper instalada para {name}", timeout=10,
                       on_click=("Baixar voz",
                                 lambda: self.download_voice(lang, on_done=lambda: self.speak(pane))))

    def download_voice(self, lang: str, parent=None, on_done=None):
        """Baixa a voz recomendada para o idioma, com progresso e cancelamento."""
        if self._download is not None:
            self.win.toast("Já há uma voz sendo baixada")
            return
        self._download = _VoiceDownload(self, lang, parent or self.win, on_done)

    def _download_finished(self):
        self._download = None


class _VoiceDownload:
    """Diálogo com a barra de progresso do download de uma voz."""

    def __init__(self, ctrl: SpeechController, lang: str, parent, on_done):
        self.ctrl = ctrl
        self.win = ctrl.win
        self.lang = lang
        self.on_done = on_done
        self.lang_name = core.lang_name(lang)
        self._cancelled = threading.Event()
        self._finished = False
        self._closed = False
        self._last_progress = 0.0

        self.bar = Gtk.ProgressBar(show_text=True, margin_top=6)
        self.bar.set_text("Consultando a lista de vozes…")
        self.dialog = new_alert(parent, "Baixando voz",
                                f"Procurando uma voz do Piper para {self.lang_name}…")
        self.dialog.add_response("cancel", "Cancelar")
        self.dialog.set_close_response("cancel")
        self.dialog.set_extra_child(self.bar)
        self.dialog.connect("response", self._on_response)
        self._pulse_id = GLib.timeout_add(120, self._on_pulse)
        present_alert(self.dialog, parent)

        threading.Thread(target=self._worker, daemon=True, name="voice-download").start()

    # -- thread ---------------------------------------------------------------
    def _worker(self):
        try:
            entry = tts.pick_download(tts.fetch_voice_index(), self.lang)
            if entry is None:
                raise tts.TtsError(f"O Piper ainda não tem voz para {self.lang_name}.",
                                   kind="voice")
            GLib.idle_add(self._on_entry, entry)
            tts.download_voice(entry, progress=self._progress,
                               is_cancelled=self._cancelled.is_set)
        except tts.Cancelled:
            GLib.idle_add(self._on_done, None, None)
        except tts.TtsError as exc:
            GLib.idle_add(self._on_done, None, exc)
        except Exception as exc:  # noqa: BLE001
            GLib.idle_add(self._on_done, None, tts.TtsError(f"Erro ao baixar a voz: {exc}"))
        else:
            GLib.idle_add(self._on_done, entry, None)

    def _progress(self, done, total):
        now = time.monotonic()
        if now - self._last_progress >= 0.1 or (total and done >= total):
            self._last_progress = now
            GLib.idle_add(self._on_progress, done, total)

    # -- interface --------------------------------------------------------------
    def _on_pulse(self):
        self.bar.pulse()
        return GLib.SOURCE_CONTINUE

    def _stop_pulse(self):
        if self._pulse_id:
            GLib.source_remove(self._pulse_id)
            self._pulse_id = 0

    def _on_entry(self, entry):
        size = tts.download_size(entry)
        body = f"Voz {entry_label(entry)} para {self.lang_name}"
        if size:
            body += f" · {format_mb(size)}"
        body += ("\nVem do repositório oficial do Piper e fica salva em "
                 f"{tts.VOICES_DIR}.")
        self.dialog.set_body(body)
        self.bar.set_text("Baixando…")
        return GLib.SOURCE_REMOVE

    def _on_progress(self, done, total):
        if self._finished:
            return GLib.SOURCE_REMOVE
        if total:
            self._stop_pulse()
            self.bar.set_fraction(min(1.0, done / total))
            self.bar.set_text(f"{format_mb(done)} de {format_mb(total)}")
        else:
            self.bar.set_text(f"{format_mb(done)} baixados")
        return GLib.SOURCE_REMOVE

    def _on_response(self, _dialog, _response):
        self._closed = True
        if not self._finished:
            self._cancelled.set()
            self.bar.set_text("Cancelando…")

    def _close(self):
        if self._closed:
            return
        self._closed = True
        if hasattr(self.dialog, "force_close"):  # Adw.AlertDialog
            self.dialog.force_close()
        else:
            self.dialog.close()

    def _on_done(self, entry, error):
        self._finished = True
        self._stop_pulse()
        self._close()
        self.ctrl._download_finished()
        if self._cancelled.is_set() and error is None and entry is None:
            self.win.toast("Download da voz cancelado")
        elif error is not None:
            self.win.toast(str(error), timeout=8)
        elif entry is not None:
            self.win.toast(f"Voz {entry_label(entry)} instalada")
            if self.on_done:
                self.on_done()
        return GLib.SOURCE_REMOVE
