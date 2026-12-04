# -*- coding: utf-8 -*-
"""
IA local na interface: servidor llama.cpp gerenciado, download de modelos,
diagnóstico do computador e o grupo "IA local" das Preferências.

A lógica (hardware, plano de GPU/RAM, processo do llama-server, download)
fica em core/local_llm.py e roda fora da thread da interface; aqui ficam só
os estados, diálogos e avisos.

Estados do servidor gerenciado:
    stopped  → parado (inicia sozinho na primeira tradução com a IA local)
    starting → iniciando/carregando o modelo (17 GB podem levar um tempo)
    ready    → pronto para traduzir
    error    → falhou ao iniciar (mensagem em .message)
"""

import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk, Pango  # noqa: E402

import core  # noqa: E402
from core import local_llm  # noqa: E402

from .utils import new_alert, open_uri, present_alert  # noqa: E402

# Preferências que mudam o processo do llama-server (exigem reiniciá-lo).
RESTART_KEYS = {"local_backend", "local_preset", "local_model_file", "local_server_path",
                "local_ctx", "local_extra_args", "local_port", "local_cpu_only",
                "local_device"}

STATE_LABELS = {
    "stopped": "parado",
    "starting": "iniciando…",
    "ready": "pronto",
    "error": "falhou",
}


class LocalAIController:
    """Estado da IA local da janela principal."""

    def __init__(self, window):
        self.win = window
        self.cfg = window.config
        self.state = "stopped"
        self.message = ""
        self.alias = ""
        self.summary = None      # local_llm.LoadSummary do servidor em uso
        self._job = 0
        self._waiters = []       # [(on_ready, on_error)]
        self._listeners = []     # funções chamadas a cada mudança de estado
        self._download = None

    # -- estado ----------------------------------------------------------------
    def add_listener(self, fn):
        self._listeners.append(fn)

    def remove_listener(self, fn):
        if fn in self._listeners:
            self._listeners.remove(fn)

    def _set_state(self, state, message=""):
        self.state, self.message = state, message
        for fn in list(self._listeners):
            try:
                fn(self)
            except Exception as exc:  # noqa: BLE001 — um ouvinte com erro não trava os outros
                print(f"[{core.APP_NAME}] {exc}")
        self.win.model_selector.update_label()

    def short_state(self) -> str:
        if self.state == "ready" and self.alias:
            return f"pronto ({self.alias})"
        return STATE_LABELS.get(self.state, self.state)

    def needs_start(self) -> bool:
        """A próxima tradução com a IA local precisa iniciar o servidor antes?"""
        if not self.cfg.local_managed():
            return False
        if self.state == "ready" and local_llm.SERVER.running:
            return False
        # Pronto, mas iniciado por outra execução (Manter rodando): confere de novo
        # só quando a tradução falhar (mark_down).
        return self.state != "ready"

    def mark_down(self):
        """A tradução não achou o servidor: volta para "parado"."""
        if self.state != "starting":
            self._set_state("stopped", "")

    # -- iniciar / parar ---------------------------------------------------------
    def ensure_running(self, on_ready=None, on_error=None):
        """Inicia o servidor (se preciso) numa thread; on_ready() quando pronto."""
        if on_ready or on_error:
            self._waiters.append((on_ready, on_error))
        if self.state == "starting":
            return
        self._job += 1
        job = self._job
        self._set_state("starting", "Iniciando a IA local…")

        def work():
            try:
                alias = local_llm.ensure_server(
                    self.cfg, is_cancelled=lambda: job != self._job,
                    on_status=lambda msg: GLib.idle_add(self._on_status, job, msg))
            except core.Cancelled:
                return
            except core.ApiError as exc:
                GLib.idle_add(self._on_failed, job, str(exc))
                return
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._on_failed, job, f"Erro inesperado: {exc}")
                return
            GLib.idle_add(self._on_ready, job, alias)

        threading.Thread(target=work, daemon=True, name="local-ai-start").start()

    def _on_status(self, job, message):
        if job == self._job and self.state == "starting":
            self._set_state("starting", message)
        return GLib.SOURCE_REMOVE

    def _on_ready(self, job, alias):
        if job != self._job:
            return GLib.SOURCE_REMOVE
        self.alias = alias
        if local_llm.SERVER.running:
            # Confirma pelo registro do llama.cpp onde o modelo foi parar.
            self.summary = local_llm.load_summary()
            print(f"[{core.APP_NAME}] IA local pronta: {alias} · {self.summary.text}",
                  flush=True)
            self._set_state("ready", f"Pronto: {alias} · {self.summary.short}")
        else:   # servidor próprio ou deixado rodando antes: sem registro nosso
            self.summary = None
            self._set_state("ready", f"Pronto: {alias}")
        notice, details = local_llm.SERVER.notice
        if notice:
            local_llm.SERVER.notice = ("", "")
            if not details:
                self.win.toast(notice, timeout=6)
            else:
                body, _sep, log = details.partition("\n\n--- registro")
                self.win.toast(notice, timeout=0, on_click=("Detalhes", lambda: show_text_dialog(
                    self.win, "IA local: troca de dispositivo", body,
                    ("--- registro" + log) if log else body)))
        waiters, self._waiters = self._waiters, []
        for on_ready, _on_error in waiters:
            if on_ready:
                on_ready()
        if not self.cfg.local_managed():
            # Servidor próprio: atualiza a lista de modelos dele.
            self.win.models.refresh(manual=False, providers=["local"], recommendations=False)
        return GLib.SOURCE_REMOVE

    def _on_failed(self, job, message):
        if job != self._job:
            return GLib.SOURCE_REMOVE
        self._set_state("error", message)
        waiters, self._waiters = self._waiters, []
        handled = False
        for _on_ready, on_error in waiters:
            if on_error:
                on_error(message)
                handled = True
        if not handled:
            self.show_error(message)
        return GLib.SOURCE_REMOVE

    def cancel_start(self):
        if self.state == "starting":
            self._job += 1
            self._waiters = []
            self._set_state("stopped", "")

    def stop(self, on_done=None):
        self._job += 1
        self._waiters = []

        def work():
            local_llm.SERVER.stop()
            local_llm.stop_detached()
            GLib.idle_add(done)

        def done():
            self.alias = ""
            self._set_state("stopped", "")
            if on_done:
                on_done()
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True, name="local-ai-stop").start()

    def restart(self):
        self.stop(on_done=lambda: self.ensure_running())

    def shutdown(self):
        """Ao fechar a janela: para o servidor, a menos que deva continuar rodando."""
        self._job += 1
        local_llm.SERVER.keep_running = bool(self.cfg.get("local_keep_running"))
        if not local_llm.SERVER.keep_running:
            local_llm.SERVER.stop(timeout=3)

    def on_settings_changed(self, keys) -> bool:
        """Chamado pelas Preferências depois de salvar. Devolve True se já
        mostrou um aviso (no lugar do "Preferências salvas")."""
        keys = set(keys)
        if not keys:
            return False
        if "local_enabled" in keys and self.cfg.get("local_enabled"):
            self.win.toast("IA local ativada: escolha o modelo em “IA local” no seletor",
                           button=("Escolher", "win.choose-model"), timeout=8)
            return True
        if not self.cfg.get("local_enabled"):
            if local_llm.SERVER.running or self.state != "stopped":
                self.stop()
            if self.cfg["provider"] == "local":
                fallback = next((p for p in core.REMOTE_PROVIDER_IDS if self.cfg.api_key(p)),
                                core.DEFAULTS["provider"])
                self.cfg["provider"] = fallback
                self.cfg.save()
                self.win.sync_from_config()
            return False
        if keys & RESTART_KEYS and (self.state in ("ready", "starting")
                                     or local_llm.SERVER.running):
            if self.cfg.local_managed():
                self.restart()
            else:
                self.stop()
        if not self.cfg.local_managed() and keys & {"local_backend", "local_base_url",
                                                    "local_enabled"}:
            self.win.models.refresh(manual=False, providers=["local"], recommendations=False)
        return False

    # -- avisos ------------------------------------------------------------------
    def show_error(self, message):
        lower = message.lower()
        if "não encontrado" in lower and "llama-server" in lower:
            self.win.toast(message.split(". ")[0], timeout=10,
                           on_click=("Como instalar", lambda: show_install_help(self.win)))
        elif "ainda não foi baixado" in lower:
            self.win.toast(message.split(":")[0], timeout=10,
                           on_click=("Baixar", lambda: self.download(self._wanted_preset())))
        else:
            first = message.splitlines()[0]
            if len(first) > 140:
                first = first[:first.find(". ", 60) + 1 or 140] or first[:140]
            log = local_llm.SERVER.last_error_log or local_llm.LocalServer.log_tail(60)
            self.win.toast(first, timeout=12,
                           on_click=("Detalhes", lambda: show_text_dialog(
                               self.win, "IA local", message, log)))

    def _wanted_preset(self):
        model = local_llm.preset(self.cfg.get("local_preset"))
        return model or local_llm.PRESETS_BY_ID[local_llm.auto_choice()]

    # -- download ----------------------------------------------------------------
    def download(self, model, parent=None, on_done=None):
        if model is None:
            return
        if self._download is not None:
            self.win.toast("Já há um modelo sendo baixado")
            return
        if model.installed:
            self.win.toast(f"{model.name} já está baixado")
            if on_done:
                on_done()
            return
        self._download = _ModelDownload(self, model, parent or self.win, on_done)

    def _download_finished(self):
        self._download = None


# ---------------------------------------------------------------------------
# Diálogos
# ---------------------------------------------------------------------------
def _mono_scroller(text, min_height=260):
    label = Gtk.Label(label=text, xalign=0, yalign=0, selectable=True, wrap=True,
                      wrap_mode=Pango.WrapMode.WORD_CHAR,
                      margin_top=6, margin_bottom=6, margin_start=8, margin_end=8)
    label.add_css_class("monospace")
    scrolled = Gtk.ScrolledWindow(child=label, min_content_height=min_height,
                                  max_content_height=480, min_content_width=560,
                                  propagate_natural_height=True)
    scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scrolled.add_css_class("card")
    return scrolled, label


def show_text_dialog(parent, heading, body, text):
    """Mensagem com um texto longo selecionável e botão Copiar."""
    scrolled, _label = _mono_scroller(text or body, 200)
    dialog = new_alert(parent, heading, body)
    dialog.set_extra_child(scrolled)
    dialog.add_response("copy", "Copiar")
    dialog.add_response("close", "Fechar")
    dialog.set_default_response("close")
    dialog.set_close_response("close")

    def on_response(_d, response):
        if response == "copy":
            parent.get_clipboard().set(f"{body}\n\n{text}".strip())

    dialog.connect("response", on_response)
    present_alert(dialog, parent)


def show_diagnosis(parent, config):
    """Relatório "Verificar este computador" (calculado numa thread)."""
    scrolled, label = _mono_scroller("Verificando GPU, RAM e programas…")
    dialog = new_alert(parent, "IA local neste computador",
                       "Estimativas para o Gemma 4. O llama.cpp deixa os especialistas do "
                       "modelo MoE na RAM e o resto na GPU (--n-cpu-moe).")
    dialog.set_extra_child(scrolled)
    dialog.add_response("copy", "Copiar")
    dialog.add_response("close", "Fechar")
    dialog.set_default_response("close")
    dialog.set_close_response("close")
    result = {"text": ""}

    def work():
        try:
            text = local_llm.diagnose(config)
        except Exception as exc:  # noqa: BLE001
            text = f"Falha ao verificar: {exc}"
        GLib.idle_add(show, text)

    def show(text):
        result["text"] = text
        label.set_label(text)
        return GLib.SOURCE_REMOVE

    def on_response(_d, response):
        if response == "copy" and result["text"]:
            parent.get_clipboard().set(result["text"])

    dialog.connect("response", on_response)
    present_alert(dialog, parent)
    threading.Thread(target=work, daemon=True, name="local-ai-diagnose").start()


def show_install_help(parent):
    text, command = local_llm.llama_install_help()
    dialog = new_alert(parent, "Instalar o llama.cpp", f"{text}\n\n{command}")
    dialog.add_response("copy", "Copiar")
    dialog.add_response("close", "Fechar")
    dialog.set_default_response("close")
    dialog.set_close_response("close")

    def on_response(_d, response):
        if response == "copy":
            parent.get_clipboard().set(command)

    dialog.connect("response", on_response)
    present_alert(dialog, parent)


class _ModelDownload:
    """Diálogo com a barra de progresso do download de um modelo GGUF."""

    def __init__(self, ctrl, model, parent, on_done):
        self.ctrl = ctrl
        self.win = ctrl.win
        self.model = model
        self.on_done = on_done
        self._cancelled = threading.Event()
        self._finished = False
        self._closed = False
        self._last = 0.0
        self._started = time.monotonic()
        self._first_done = None

        self.bar = Gtk.ProgressBar(show_text=True, margin_top=6)
        self.bar.set_text("Conectando…")
        body = (f"{model.name} · {local_llm.human_size(model.size)}\n"
                f"Recomendado: {model.requirements}\n"
                f"Do Hugging Face ({model.repo}) para {local_llm.MODELS_DIR}.\n"
                "Pode fechar: o download continua de onde parou na próxima vez.")
        self.dialog = new_alert(parent, "Baixando modelo de IA local", body)
        self.dialog.add_response("cancel", "Cancelar")
        self.dialog.set_close_response("cancel")
        self.dialog.set_extra_child(self.bar)
        self.dialog.connect("response", self._on_response)
        present_alert(self.dialog, parent)
        threading.Thread(target=self._worker, daemon=True, name="model-download").start()

    def _worker(self):
        try:
            local_llm.download_model(self.model, progress=self._progress,
                                     is_cancelled=self._cancelled.is_set)
        except core.Cancelled:
            GLib.idle_add(self._done, None)
        except core.ApiError as exc:
            GLib.idle_add(self._done, str(exc))
        except Exception as exc:  # noqa: BLE001
            GLib.idle_add(self._done, f"Erro ao baixar o modelo: {exc}")
        else:
            GLib.idle_add(self._done, "")

    def _progress(self, done, total):
        now = time.monotonic()
        if self._first_done is None:
            self._first_done = (now, done)
        if now - self._last >= 0.25 or done >= total:
            self._last = now
            GLib.idle_add(self._on_progress, done, total, now)

    def _on_progress(self, done, total, now):
        if self._finished:
            return GLib.SOURCE_REMOVE
        t0, d0 = self._first_done
        speed = (done - d0) / max(0.001, now - t0)
        text = f"{local_llm.human_size(done)} de {local_llm.human_size(total)}"
        if speed > 0 and now - t0 > 2:
            eta = (total - done) / speed
            text += f" · {local_llm.human_size(speed)}/s · faltam {int(eta // 60)} min"
        self.bar.set_fraction(min(1.0, done / total) if total else 0)
        self.bar.set_text(text)
        return GLib.SOURCE_REMOVE

    def _on_response(self, _dialog, _response):
        self._closed = True
        if not self._finished:
            self._cancelled.set()

    def _close(self):
        if self._closed:
            return
        self._closed = True
        if hasattr(self.dialog, "force_close"):
            self.dialog.force_close()
        else:
            self.dialog.close()

    def _done(self, error):
        self._finished = True
        self._close()
        self.ctrl._download_finished()
        if error is None:
            self.win.toast("Download pausado: continua de onde parou na próxima vez")
        elif error:
            self.win.toast(error, timeout=10)
        else:
            self.win.toast(f"{self.model.name} pronto para usar")
            local_llm.auto_choice(refresh=True)   # um modelo baixado pode virar o automático
            self.win.model_selector.update_label()
            if self.on_done:
                self.on_done()
        return GLib.SOURCE_REMOVE


# ---------------------------------------------------------------------------
# Grupo "IA local" das Preferências
# ---------------------------------------------------------------------------
def _spin_row(title, value, lower, upper, step, on_change, subtitle=None):
    if hasattr(Adw, "SpinRow"):  # libadwaita >= 1.4
        row = Adw.SpinRow.new_with_range(lower, upper, step)
        row.set_title(title)
        row.set_value(value)
        row.connect("notify::value", lambda r, _p: on_change(int(r.get_value())))
    else:
        row = Adw.ActionRow(title=title)
        spin = Gtk.SpinButton.new_with_range(lower, upper, step)
        spin.set_value(value)
        spin.set_valign(Gtk.Align.CENTER)
        spin.connect("value-changed", lambda s: on_change(int(s.get_value())))
        row.add_suffix(spin)
    if subtitle:
        row.set_subtitle(subtitle)
    return row


class LocalPreferencesGroup:
    """Monta o grupo "IA local" do diálogo de Preferências (rascunho + Salvar)."""

    BACKENDS = ["managed", "server"]
    BACKEND_LABELS = ["Gerenciado pelo app (llama.cpp)",
                      "Servidor próprio (Ollama, LM Studio, llama-server)"]

    def __init__(self, prefs):
        self.prefs = prefs
        self.win = prefs.win
        self.cfg = prefs.cfg
        self.ctrl = prefs.win.local
        self.preset_ids = [local_llm.AUTO] + [m.id for m in local_llm.PRESETS]
        self.group = Adw.PreferencesGroup(
            title="IA local (no seu computador)",
            description="Traduz sem internet: o texto não sai do computador. Com o Gemma 4 "
                        "26B A4B, uma GPU de 4 a 8 GB basta, mas é preciso RAM: 24-32 GB.")
        self._managed_rows = []
        self._build()
        self.ctrl.add_listener(self._on_state)
        self._sync_visibility()
        self._on_state(self.ctrl)

    def _build(self):
        p, g = self.prefs, self.group

        enable = Adw.SwitchRow(title="Usar IA local",
                               subtitle="Ligue e clique em Salvar: os modelos aparecem no "
                                        "seletor (Ctrl+M) em “IA local”")
        self.enable_row = enable
        enable.set_active(bool(self.cfg.get("local_enabled")))
        enable.connect("notify::active", lambda r, _p: p._set("local_enabled", r.get_active()))
        g.add(enable)

        check = Adw.ActionRow(title="Este computador dá conta?",
                              subtitle="Mostra GPU, RAM, o modelo indicado e o comando usado")
        btn = Gtk.Button(label="Verificar", valign=Gtk.Align.CENTER)
        btn.connect("clicked", lambda _b: show_diagnosis(p, self.cfg))
        check.add_suffix(btn)
        g.add(check)

        backend = self.cfg.get("local_backend", "managed")
        self.backend_row = Adw.ComboRow(title="Servidor",
                                        model=Gtk.StringList.new(self.BACKEND_LABELS))
        self.backend_row.set_selected(self.BACKENDS.index(backend)
                                      if backend in self.BACKENDS else 0)
        self.backend_row.connect("notify::selected", self._on_backend)
        g.add(self.backend_row)

        # -- modo gerenciado -----------------------------------------------------
        # Na lista, cada modelo mostra a VRAM e a RAM recomendadas ao lado do
        # nome (duas linhas, sem cortar); no campo fechado, só o nome.
        labels = ["Automático"] + [m.name for m in local_llm.PRESETS]
        self.model_row = Adw.ComboRow(title="Modelo", model=Gtk.StringList.new(labels))
        self.model_row.set_list_factory(self._model_list_factory())
        current = self.cfg.get("local_preset") or local_llm.AUTO
        self.model_row.set_selected(self.preset_ids.index(current)
                                    if current in self.preset_ids else 0)
        self.model_row.connect("notify::selected", self._on_preset)
        self.model_row.set_subtitle("VRAM = memória da placa de vídeo · RAM = memória do sistema")
        self._managed(self.model_row)

        self.file_row = Adw.ActionRow(title="Arquivo do modelo")
        self.download_btn = Gtk.Button(label="Baixar", valign=Gtk.Align.CENTER)
        self.download_btn.add_css_class("suggested-action")
        self.download_btn.connect("clicked", lambda _b: self._download())
        folder = Gtk.Button(icon_name="folder-open-symbolic", valign=Gtk.Align.CENTER,
                            tooltip_text="Abrir a pasta dos modelos")
        folder.add_css_class("flat")
        folder.connect("clicked", lambda _b: self._open_models_dir())
        self.file_row.add_suffix(self.download_btn)
        self.file_row.add_suffix(folder)
        self._managed(self.file_row)

        self.server_row = Adw.ActionRow(title="Servidor llama.cpp")
        self.server_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        self.server_btn.connect("clicked", lambda _b: self._toggle_server())
        self.server_row.add_suffix(self.server_btn)
        g.add(self.server_row)

        # -- servidor próprio ----------------------------------------------------
        self.url_row = Adw.EntryRow(title="Endereço do servidor (API compatível com a OpenAI)")
        self.url_row.set_text(self.cfg.get("local_base_url", ""))
        self.url_row.set_tooltip_text("Ollama: http://127.0.0.1:11434/v1\n"
                                      "LM Studio: http://127.0.0.1:1234/v1\n"
                                      "llama-server: http://127.0.0.1:8080/v1")
        self.url_row.connect("changed", lambda r: p._set("local_base_url", r.get_text().strip()))
        g.add(self.url_row)
        self.url_hint = Adw.ActionRow(
            title="Exemplos",
            subtitle="Ollama: …:11434/v1 (ollama pull gemma4:26b) · LM Studio: …:1234/v1")
        self.url_hint.add_css_class("dim-label")
        g.add(self.url_hint)

        # -- avançado (gerenciado) -----------------------------------------------
        adv = Adw.ExpanderRow(title="Avançado", subtitle="llama-server, contexto, porta")
        self._managed(adv)

        self.bin_row = Adw.ActionRow(title="llama-server", subtitle="Procurando…")
        self.bin_help = Gtk.Button(label="Como instalar", valign=Gtk.Align.CENTER,
                                   visible=False)
        self.bin_help.connect("clicked", lambda _b: show_install_help(p))
        self.bin_row.add_suffix(self.bin_help)
        adv.add_row(self.bin_row)

        path_row = Adw.EntryRow(title="Programa llama-server (vazio: procurar sozinho)",
                                show_apply_button=True)
        path_row.set_text(self.cfg.get("local_server_path", ""))
        path_row.connect("changed", lambda r: p._set("local_server_path", r.get_text().strip()))
        path_row.connect("apply", lambda r: self._check_binary(r.get_text().strip()))
        adv.add_row(path_row)

        gguf_row = Adw.EntryRow(title="Arquivo .gguf próprio (substitui o modelo acima)",
                                show_apply_button=True)
        gguf_row.set_text(self.cfg.get("local_model_file", ""))
        gguf_row.connect("changed", lambda r: p._set("local_model_file", r.get_text().strip()))
        gguf_row.connect("apply", lambda _r: self._update_file_row())
        adv.add_row(gguf_row)

        adv.add_row(_spin_row("Contexto (tokens)", int(self.cfg.get("local_ctx") or 0),
                              0, 131072, 1024, lambda v: p._set("local_ctx", v),
                              subtitle="0 = automático (4096 ou 8192)"))
        adv.add_row(_spin_row("Porta", int(self.cfg.get("local_port") or local_llm.DEFAULT_PORT),
                              1024, 65535, 1, lambda v: p._set("local_port", v),
                              subtitle="Só em 127.0.0.1: o servidor não fica exposto na rede"))
        extra = Adw.EntryRow(title="Argumentos extras (ex.: --n-cpu-moe 24 -ctk q8_0)")
        extra.set_text(self.cfg.get("local_extra_args", ""))
        extra.connect("changed", lambda r: p._set("local_extra_args", r.get_text().strip()))
        adv.add_row(extra)
        self.device_row = Adw.ComboRow(title="Dispositivo",
                                       subtitle="Procurando as GPUs que o llama.cpp enxerga…")
        self._device_ids = []
        self._device_lock = False
        self._fill_devices([])
        self.device_row.connect("notify::selected", self._on_device)
        adv.add_row(self.device_row)
        keep = Adw.SwitchRow(title="Manter o servidor rodando ao fechar o app",
                             subtitle="Abre mais rápido da próxima vez, mas segura a RAM e a VRAM")
        keep.set_active(bool(self.cfg.get("local_keep_running")))
        keep.connect("notify::active", lambda r, _p: p._set("local_keep_running", r.get_active()))
        adv.add_row(keep)

        self._check_binary(self.cfg.get("local_server_path", ""))
        self._update_file_row()

    # -- dispositivo (GPU/CPU) ---------------------------------------------------
    def _current_device(self):
        if self.prefs._value("local_cpu_only"):
            return "none"
        return (self.prefs._value("local_device") or "").strip()

    def _fill_devices(self, devices):
        """Automático, Só CPU e as GPUs que o llama.cpp listou (--list-devices)."""
        current = self._current_device()
        ids = ["", "none"] + [d.name for d in devices]
        labels = ["Automático", "Só CPU (sem GPU)"] + [d.label for d in devices]
        if current not in ids:   # escolhido antes, mas não listado agora
            ids.append(current)
            labels.append(f"{current} (não encontrado)")
        self._device_ids = ids
        self._device_lock = True
        try:
            self.device_row.set_model(Gtk.StringList.new(labels))
            self.device_row.set_selected(ids.index(current))
        finally:
            self._device_lock = False

    def _on_device(self, row, _pspec):
        if self._device_lock:
            return
        idx = row.get_selected()
        if not 0 <= idx < len(self._device_ids):
            return
        dev = self._device_ids[idx]
        self.prefs._set("local_cpu_only", dev == "none")
        self.prefs._set("local_device", "" if dev in ("", "none") else dev)
        # Escolha manual: o app não troca sozinho depois.
        self.prefs._set("local_auto_sig", "")

    def _load_devices(self, binary):
        def work():
            devices = binary.devices() if binary else []
            GLib.idle_add(show, devices)

        def show(devices):
            self._fill_devices(devices)
            if not binary:
                self.device_row.set_subtitle("llama-server não encontrado")
            elif not devices:
                self.device_row.set_subtitle("O llama.cpp não encontrou GPU: roda só na CPU")
            else:
                names = [d.description.split("(")[0].strip() for d in devices]
                dup = any(names.count(n) > 1 for n in names if n)
                self.device_row.set_subtitle(
                    "A mesma GPU aparece em dois backends: escolha um (Vulkan costuma ser o "
                    "mais simples)" if dup else "Automático: o app troca de backend ou vai "
                    "para a CPU sozinho se a GPU falhar")
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True, name="llama-devices").start()

    def _model_list_factory(self):
        factory = Gtk.SignalListItemFactory()

        def setup(_f, item):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                          margin_top=4, margin_bottom=4)
            name = Gtk.Label(xalign=0)
            req = Gtk.Label(xalign=0)
            req.add_css_class("dim-label")
            req.add_css_class("caption")
            box.append(name)
            box.append(req)
            item.set_child(box)

        def bind(_f, item):
            box = item.get_child()
            name, req = box.get_first_child(), box.get_last_child()
            pos = item.get_position()
            if pos == 0:
                name.set_label("Automático")
                req.set_label("O melhor para este computador")
            else:
                model = local_llm.PRESETS[pos - 1]
                name.set_label(model.name)
                req.set_label(model.requirements + " · " + local_llm.human_size(model.size))

        factory.connect("setup", setup)
        factory.connect("bind", bind)
        return factory

    def focus(self):
        self.enable_row.grab_focus()
        return GLib.SOURCE_REMOVE

    def dispose(self):
        """O diálogo fechou: para de acompanhar o estado do servidor."""
        self.ctrl.remove_listener(self._on_state)

    def _managed(self, row):
        self.group.add(row)
        self._managed_rows.append(row)

    # -- eventos -----------------------------------------------------------------
    def _backend(self):
        return self.prefs._value("local_backend") or "managed"

    def _on_backend(self, row, _pspec):
        idx = row.get_selected()
        if 0 <= idx < len(self.BACKENDS):
            self.prefs._set("local_backend", self.BACKENDS[idx])
        self._sync_visibility()
        self._on_state(self.ctrl)

    def _on_preset(self, row, _pspec):
        idx = row.get_selected()
        if 0 <= idx < len(self.preset_ids):
            self.prefs._set("local_preset", self.preset_ids[idx])
        self._update_file_row()

    def _sync_visibility(self):
        managed = self._backend() == "managed"
        for row in self._managed_rows:
            row.set_visible(managed)
        self.url_row.set_visible(not managed)
        self.url_hint.set_visible(not managed)

    def _selected_model(self):
        pid = self.prefs._value("local_preset") or local_llm.AUTO
        return local_llm.preset(pid)

    def _update_file_row(self):
        custom = (self.prefs._value("local_model_file") or "").strip()
        if custom:
            from pathlib import Path
            exists = Path(custom).expanduser().is_file()
            self.file_row.set_subtitle(f"{custom} · " + ("encontrado" if exists
                                                         else "arquivo não encontrado"))
            self.download_btn.set_visible(False)
            return
        model = self._selected_model()
        if model is None:
            self.file_row.set_subtitle("Calculando o modelo indicado…")
            self.download_btn.set_visible(False)

            def work():
                rec = local_llm.PRESETS_BY_ID[local_llm.auto_choice()]
                GLib.idle_add(show_auto, rec)

            def show_auto(rec):
                if self._selected_model() is None and not self.prefs._value("local_model_file"):
                    self._show_model(rec, prefix="Automático → ")
                return GLib.SOURCE_REMOVE

            threading.Thread(target=work, daemon=True, name="local-ai-recommend").start()
            return
        self._show_model(model)

    def _show_model(self, model, prefix=""):
        self._shown_model = model
        state = "baixado" if model.installed else f"não baixado ({local_llm.human_size(model.size)})"
        self.file_row.set_subtitle(f"{prefix}{model.name} · {state}\n"
                                   f"Recomendado: {model.requirements}\n{model.summary}")
        self.download_btn.set_visible(not model.installed)

    def _download(self):
        model = getattr(self, "_shown_model", None) or self._selected_model()
        if model is None:
            model = local_llm.PRESETS_BY_ID[local_llm.auto_choice()]
        self.ctrl.download(model, parent=self.prefs, on_done=self._update_file_row)

    def _open_models_dir(self):
        try:
            local_llm.MODELS_DIR.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.win.toast(f"Não foi possível criar {local_llm.MODELS_DIR}: {exc}")
            return
        open_uri(self.win, local_llm.MODELS_DIR.as_uri())

    def _check_binary(self, path):
        self.bin_row.set_subtitle("Procurando…")
        self.bin_help.set_visible(False)

        def work():
            info = local_llm.find_llama_server(path, refresh=True)
            if info is not None:
                _ = info.owner   # consulta o pacman aqui, fora da interface
            GLib.idle_add(show, info)

        def show(info):
            if info is None:
                where = f" em “{path}”" if path else ""
                self.bin_row.set_subtitle(f"Não encontrado{where}")
                self.bin_help.set_visible(True)
            else:
                moe = "" if info.has("--n-cpu-moe") else " · sem --n-cpu-moe (antigo)"
                owner = f" · {info.owner}" if info.owner else ""
                self.bin_row.set_subtitle(info.display + owner + moe)
            self._load_devices(info)
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True, name="llama-check").start()

    def _toggle_server(self):
        if self.ctrl.state in ("ready", "starting"):
            if self.ctrl.state == "starting":
                self.ctrl.cancel_start()
            self.ctrl.stop()
            return
        if any(k.startswith("local_") for k in self.prefs._draft):
            self.win.toast("Salve as preferências antes de iniciar o servidor")
            return
        if not self.cfg.get("local_enabled"):
            self.win.toast("Ative “Usar IA local” e salve as preferências")
            return
        self.ctrl.ensure_running()

    def _on_state(self, ctrl):
        managed = self._backend() == "managed"
        self.server_row.set_title("Servidor llama.cpp" if managed else "Conexão com o servidor")
        text = {"stopped": "Parado · inicia sozinho na primeira tradução" if managed
                else "Não verificado",
                "starting": ctrl.message or "Iniciando…",
                "ready": ctrl.message or "Pronto",
                "error": (ctrl.message or "Falhou").splitlines()[0]}.get(ctrl.state, "")
        self.server_row.set_subtitle(text)
        if ctrl.state in ("ready", "starting"):
            self.server_btn.set_label("Parar" if managed else "Desconectar")
            self.server_btn.remove_css_class("suggested-action")
        else:
            self.server_btn.set_label("Iniciar" if managed else "Testar")
            self.server_btn.add_css_class("suggested-action")
