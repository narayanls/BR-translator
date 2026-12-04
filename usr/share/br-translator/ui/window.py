# -*- coding: utf-8 -*-
"""Janela principal do BR-translator."""

import threading
import traceback
from datetime import datetime

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

import core  # noqa: E402

from core import tts, updater  # noqa: E402

from .local_ai import LocalAIController  # noqa: E402
from .model_selector import ModelSelector, remember_recent  # noqa: E402
from .model_updates import ModelUpdateManager  # noqa: E402
from .preferences import PreferencesDialog  # noqa: E402
from .speech import SpeechController  # noqa: E402
from .updates import UpdateManager  # noqa: E402
from .utils import (  # noqa: E402
    INVALID_POS,
    SWAP_ICON,
    apply_window_opacity,
    buffer_text,
    icon_button,
    make_dropdown,
    show_message,
)

SHORTCUTS = [
    ("Ctrl + Enter", "Traduzir"),
    ("Esc", "Cancelar a tradução ou parar a leitura"),
    ("Ctrl + Shift + O", "Ouvir o texto original"),
    ("Ctrl + Shift + T", "Ouvir a tradução"),
    ("Ctrl + Shift + S", "Inverter idiomas e textos"),
    ("Ctrl + Shift + C", "Copiar a tradução"),
    ("Ctrl + M", "Escolher o modelo de IA"),
    ("Ctrl + L", "Limpar os textos"),
    ("Ctrl + H", "Abrir o histórico"),
    ("Ctrl + ,", "Preferências"),
    ("Ctrl + Q", "Sair"),
]


class TranslatorWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application):
        super().__init__(application=app, title=core.APP_NAME)
        self.app = app
        self.config = app.config
        self.history = app.history
        self.set_default_size(int(self.config["window_width"]), int(self.config["window_height"]))
        self.set_size_request(420, 420)
        self.add_css_class("br-window")  # alvo da transparência do fundo (ui/utils.py)

        self._request_id = 0
        self._busy = False
        self._auto_source = 0
        self._suppress = False
        self._last_result = None
        self._current_key = ""
        self._actions = {}
        self._detected = ("", None)  # (texto original, idioma detectado pela IA)
        self._local_retried = False  # já reiniciou a IA local nesta tradução?

        self.src_codes = [core.AUTO] + [c for c, _n, _p in core.LANGUAGES]
        self.tgt_codes = [c for c, _n, _p in core.LANGUAGES]

        self.updates = UpdateManager(self)
        self.models = ModelUpdateManager(self)
        self.speech = SpeechController(self)  # botões "Ouvir" (Piper)
        self.local = LocalAIController(self)    # IA local (llama.cpp/Ollama)

        self._build_ui()
        self._setup_actions()
        self.local.add_listener(self._on_local_state)
        self.sync_from_config()
        self.connect("close-request", self._on_close_request)
        self.src_view.grab_focus()

        # Verifica atualizações alguns segundos depois de abrir, sem atrasar a janela.
        GLib.timeout_add_seconds(3, lambda: (self.updates.auto_check(), GLib.SOURCE_REMOVE)[1])
        # Lista de modelos: atualiza sozinha na primeira abertura do dia.
        GLib.timeout_add_seconds(2, lambda: (self.models.auto_refresh(), GLib.SOURCE_REMOVE)[1])

    # -- construção ---------------------------------------------------------
    def _build_ui(self):
        header = Adw.HeaderBar()
        self.window_title = Adw.WindowTitle(title=core.APP_NAME)
        header.set_title_widget(self.window_title)

        # Um seletor só para os modelos dos dois provedores: o modelo define o provedor.
        self.model_selector = ModelSelector(self)
        header.pack_start(self.model_selector)

        menu = Gio.Menu()
        menu.append("Preferências", "win.preferences")
        menu.append("IA local…", "win.local-ai")
        menu.append("Atalhos de teclado", "win.shortcuts")
        menu.append("Verificar atualizações", "win.check-updates")
        menu.append(f"Sobre o {core.APP_NAME}", "win.about")
        menu_btn = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                  tooltip_text="Menu principal")
        if hasattr(menu_btn, "set_primary"):
            menu_btn.set_primary(True)
        header.pack_end(menu_btn)

        self.history_popover = Gtk.Popover()
        self.history_popover.connect("show", self._refresh_history)
        self.history_btn = Gtk.MenuButton(icon_name="document-open-recent-symbolic",
                                          tooltip_text="Histórico (Ctrl+H)",
                                          popover=self.history_popover)
        header.pack_end(self.history_btn)

        # Barra de idiomas
        langbar = Gtk.Box(spacing=6)
        self.src_dd = make_dropdown([core.lang_name(c) for c in self.src_codes],
                                    "Idioma de origem", searchable=True)
        self.src_dd.set_hexpand(True)
        self.src_dd.add_css_class("br-solid")
        self.src_dd.connect("notify::selected", self._on_lang_changed)

        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        if theme.has_icon(SWAP_ICON):
            self.swap_btn = icon_button(SWAP_ICON, "Inverter idiomas (Ctrl+Shift+S)", flat=False)
        else:
            self.swap_btn = Gtk.Button(label="⇄", tooltip_text="Inverter idiomas (Ctrl+Shift+S)")
        self.swap_btn.set_action_name("win.swap")
        self.swap_btn.add_css_class("br-solid")  # opaco mesmo com o fundo translúcido

        self.tgt_dd = make_dropdown([core.lang_name(c) for c in self.tgt_codes],
                                    "Idioma de destino", searchable=True)
        self.tgt_dd.set_hexpand(True)
        self.tgt_dd.add_css_class("br-solid")
        self.tgt_dd.connect("notify::selected", self._on_lang_changed)

        langbar.append(self.src_dd)
        langbar.append(self.swap_btn)
        langbar.append(self.tgt_dd)

        # Painéis de texto
        self.panes = Gtk.Box(spacing=12, homogeneous=True, vexpand=True)

        src_pane, self.src_view, self.src_placeholder = self._make_text_pane(
            "Digite ou cole o texto aqui…")
        src_bar = Gtk.Box(spacing=4)
        src_bar.add_css_class("br-pane-toolbar")
        self.count_label = Gtk.Label(xalign=0, hexpand=True)
        self.count_label.add_css_class("dim-label")
        self.count_label.add_css_class("br-status")
        src_bar.append(self.count_label)
        src_bar.append(self.speech.make_button("source"))
        clear_btn = icon_button("edit-clear-all-symbolic", "Limpar (Ctrl+L)")
        clear_btn.set_action_name("win.clear")
        src_bar.append(clear_btn)
        src_bar.append(icon_button("edit-copy-symbolic", "Copiar texto original",
                                   lambda _b: self.copy_source()))
        src_pane.append(src_bar)

        tgt_pane, self.tgt_view, self.tgt_placeholder = self._make_text_pane(
            "A tradução aparecerá aqui")
        tgt_bar = Gtk.Box(spacing=6)
        tgt_bar.add_css_class("br-pane-toolbar")
        self.spinner = Gtk.Spinner(visible=False)
        self.status_label = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
        self.status_label.add_css_class("dim-label")
        self.status_label.add_css_class("br-status")
        copy_btn = icon_button("edit-copy-symbolic", "Copiar tradução (Ctrl+Shift+C)")
        copy_btn.set_action_name("win.copy-translation")
        tgt_bar.append(self.spinner)
        tgt_bar.append(self.status_label)
        tgt_bar.append(self.speech.make_button("target"))
        tgt_bar.append(copy_btn)
        tgt_pane.append(tgt_bar)

        self.panes.append(src_pane)
        self.panes.append(tgt_pane)

        # Abaixo dos balões: tom (esquerda), Traduzir (centro), temperatura (direita).
        self.controls = self._build_controls()

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                       margin_top=6, margin_bottom=12, margin_start=12, margin_end=12)
        body.append(langbar)
        body.append(self.panes)
        body.append(self.controls)

        # Faixa "nova versão disponível" (aparece só quando há atualização).
        self.update_banner = None
        if hasattr(Adw, "Banner"):  # libadwaita >= 1.3
            self.update_banner = Adw.Banner(button_label="Ver novidades", revealed=False)
            self.update_banner.connect("button-clicked",
                                       lambda *_: self.updates.show_release_dialog())

        self.toasts = Adw.ToastOverlay(child=body)
        if hasattr(Adw, "ToolbarView"):  # libadwaita >= 1.4
            view = Adw.ToolbarView(content=self.toasts)
            view.add_top_bar(header)
            if self.update_banner:
                view.add_top_bar(self.update_banner)
        else:
            view = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            view.append(header)
            if self.update_banner:
                view.append(self.update_banner)
            view.append(self.toasts)
        self.set_content(view)

        # Em janelas estreitas os painéis ficam um embaixo do outro.
        if hasattr(Adw, "Breakpoint"):
            bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 720sp"))
            bp.connect("apply", lambda *_: self._set_narrow(True))
            bp.connect("unapply", lambda *_: self._set_narrow(False))
            self.add_breakpoint(bp)

        src_buf = self.src_view.get_buffer()
        src_buf.connect("changed", self._on_source_changed)
        self.tgt_view.get_buffer().connect("changed", self._on_target_changed)
        self._on_source_changed(src_buf)

    def _build_controls(self) -> Gtk.CenterBox:
        tone_box = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
        tone_label = Gtk.Label(label="Tom")
        tone_label.add_css_class("dim-label")
        self.tone_dd = make_dropdown([t[1] for t in core.TONES], "Tom da tradução")
        self.tone_dd.add_css_class("br-solid")
        self.tone_dd.connect("notify::selected", self._on_tone_changed)
        tone_box.append(tone_label)
        tone_box.append(self.tone_dd)

        self.translate_btn = Gtk.Button(label="Traduzir", tooltip_text="Traduzir (Ctrl+Enter)",
                                        valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        self.translate_btn.add_css_class("suggested-action")
        self.translate_btn.add_css_class("pill")
        self.translate_btn.add_css_class("br-translate")
        self.translate_btn.connect("clicked", self._on_translate_clicked)

        temp_box = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
        temp_label = Gtk.Label(label="Temperatura")
        temp_label.add_css_class("dim-label")
        self.temp_label = temp_label
        self.temp_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.0, 1.5, 0.1)
        self.temp_scale.set_size_request(150, -1)
        self.temp_scale.set_digits(1)
        self.temp_scale.set_draw_value(True)
        self.temp_scale.set_value_pos(Gtk.PositionType.RIGHT)
        self.temp_scale.set_round_digits(1)
        self.temp_scale.set_tooltip_text("Baixa: tradução mais fiel e previsível.\n"
                                         "Alta: mais livre e criativa.")
        self.temp_scale.add_mark(0.2, Gtk.PositionType.BOTTOM, None)
        self.temp_scale.connect("value-changed", self._on_temperature_changed)
        temp_box.append(temp_label)
        temp_box.append(self.temp_scale)
        self.temp_box = temp_box

        controls = Gtk.CenterBox()
        controls.add_css_class("br-controls")
        controls.set_start_widget(tone_box)
        controls.set_center_widget(self.translate_btn)
        controls.set_end_widget(temp_box)
        self._controls_parts = (tone_box, temp_box)
        return controls

    def _set_narrow(self, narrow):
        """Layout compacto: balões e controles empilhados."""
        vertical, horizontal = Gtk.Orientation.VERTICAL, Gtk.Orientation.HORIZONTAL
        self.panes.set_orientation(vertical if narrow else horizontal)
        self.controls.set_orientation(vertical if narrow else horizontal)
        # No cabeçalho estreito, mostra só o nome do modelo.
        self.model_selector.provider_label.set_visible(not narrow)
        for part in self._controls_parts:
            part.set_halign(Gtk.Align.CENTER if narrow else Gtk.Align.FILL)
            part.set_margin_top(4 if narrow else 0)
            part.set_margin_bottom(4 if narrow else 0)

    def _make_text_pane(self, placeholder):
        pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        pane.add_css_class("card")
        pane.add_css_class("br-pane")
        view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False,
                            left_margin=14, right_margin=14, top_margin=12, bottom_margin=12)
        view.add_css_class("br-text")
        scrolled = Gtk.ScrolledWindow(child=view, vexpand=True, hexpand=True,
                                      min_content_height=140)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        label = Gtk.Label(label=placeholder, xalign=0, halign=Gtk.Align.START,
                          valign=Gtk.Align.START, margin_start=16, margin_top=12,
                          can_target=False)
        label.add_css_class("br-placeholder")
        overlay = Gtk.Overlay(child=scrolled, vexpand=True)
        overlay.add_overlay(label)
        pane.append(overlay)
        return pane, view, label

    def _setup_actions(self):
        def add(name, callback, accels=None):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda *_: callback())
            self.add_action(action)
            self._actions[name] = action
            if accels:
                self.app.set_accels_for_action(f"win.{name}", accels)

        add("translate", self.start_translation, ["<Control>Return", "<Control>KP_Enter"])
        add("cancel", self._on_escape, ["Escape"])
        add("swap", self.swap_languages, ["<Control><Shift>s"])
        add("copy-translation", self.copy_translation, ["<Control><Shift>c"])
        add("clear", self.clear_texts, ["<Control>l"])
        add("history", self.history_btn.popup, ["<Control>h"])
        add("preferences", self.show_preferences, ["<Control>comma"])
        add("local-ai", lambda: self.show_preferences(focus="local"))
        add("shortcuts", self.show_shortcuts)
        add("about", self.show_about)
        add("choose-model", self.model_selector.popup, ["<Control>m"])
        add("check-updates", lambda: self.updates.check(manual=True))
        add("show-update", self.updates.show_release_dialog)
        add("listen-source", lambda: self.speech.toggle("source"), ["<Control><Shift>o"])
        add("listen-translation", lambda: self.speech.toggle("target"), ["<Control><Shift>t"])
        self._actions["cancel"].set_enabled(False)

    # -- sincronização com a configuração -----------------------------------
    def sync_from_config(self):
        cfg = self.config
        self._suppress = True
        try:
            src = cfg.get("source_lang", core.AUTO)
            tgt = cfg.get("target_lang", "pt-BR")
            self.src_dd.set_selected(self.src_codes.index(src) if src in self.src_codes else 0)
            self.tgt_dd.set_selected(self.tgt_codes.index(tgt) if tgt in self.tgt_codes else 0)
            self.tone_dd.set_selected(core.TONE_IDS.index(cfg["tone"]))
            self.temp_scale.set_value(float(cfg.get("temperature", 0.2)))
        finally:
            self._suppress = False
        self.model_selector.update_label()
        self._update_temperature_lock()
        apply_window_opacity(cfg.get("window_opacity", 100))

    TEMP_TOOLTIP = "Baixa: tradução mais fiel e previsível.\nAlta: mais livre e criativa."

    def _update_temperature_lock(self):
        """Modelos como S5 e S5-nano só aceitam uma temperatura: mostra o valor
        obrigatório e trava o controle. Ao trocar de modelo, volta o valor do
        usuário (que nunca é sobrescrito na configuração)."""
        pid = self.config["provider"]
        model = self.config.model(pid)
        fixed = self.config.catalog.fixed_temperature(pid, model)
        self._suppress = True
        try:
            if fixed is not None:
                self.temp_label.set_label("Temperatura fixa")
                self.temp_scale.set_value(fixed)
                self.temp_box.set_tooltip_text(
                    f"O modelo {model} só aceita temperatura {fixed:.1f}".replace(".", ","))
                self.temp_scale.set_tooltip_text(None)
            else:
                self.temp_label.set_label("Temperatura")
                self.temp_scale.set_value(float(self.config.get("temperature", 0.2)))
                self.temp_box.set_tooltip_text(None)
                self.temp_scale.set_tooltip_text(self.TEMP_TOOLTIP)
        finally:
            self._suppress = False
        self.temp_box.set_sensitive(fixed is None)

    def select_model(self, pid, model):
        """Chamado pelo seletor: o modelo escolhido define o provedor. O
        recomendado liga o modo automático (segue as próximas recomendações)."""
        catalog = self.config.catalog
        if pid == "local" and self.config.local_managed():
            self._select_local_preset(model)
            return
        auto = model.casefold() == catalog.default_model(pid).casefold()
        self.config["provider"] = pid
        self.config.set_model(pid, model, auto=auto)
        if auto:
            self.config[f"{pid}_model_last"] = catalog.default_model(pid)
        remember_recent(self.config, pid, model)
        self.config.save()
        self.model_selector.update_label()
        self._update_temperature_lock()
        if not self.config.provider_ready(pid):
            self.toast(f"Configure a chave de API do {core.PROVIDERS[pid].name}",
                       button=("Configurar", "win.preferences"))
        elif catalog.is_available(pid, model) is False:
            self.toast(f"{model} não aparece na lista atual do {core.PROVIDERS[pid].name}")
        self._maybe_auto(300)

    def _select_local_preset(self, model_id):
        """Modo gerenciado: o "modelo" é um dos modelos sugeridos (ou o .gguf próprio)."""
        from core import local_llm
        cfg = self.config
        previous = cfg.model("local") if cfg["provider"] == "local" else ""
        cfg["provider"] = "local"
        preset = local_llm.preset(model_id)
        if preset is not None:
            cfg["local_preset"] = preset.id
            cfg["local_model_file"] = ""
        remember_recent(cfg, "local", model_id)
        cfg.save()
        self.model_selector.update_label()
        self._update_temperature_lock()
        if preset is not None and not preset.installed:
            self.toast(f"{preset.name} ainda não foi baixado "
                       f"({local_llm.human_size(preset.size)})", timeout=10,
                       on_click=("Baixar", lambda: self.local.download(preset)))
            return
        if previous and previous != cfg.model("local") and self.local.state == "ready":
            self.local.restart()   # troca o modelo carregado no servidor
        self._maybe_auto(300)

    def set_languages(self, source=None, target=None):
        if source in self.src_codes:
            self.src_dd.set_selected(self.src_codes.index(source))
        if target in self.tgt_codes:
            self.tgt_dd.set_selected(self.tgt_codes.index(target))

    # -- eventos ------------------------------------------------------------
    def _on_lang_changed(self, _dd, _pspec):
        if self._suppress:
            return
        s, t = self.src_dd.get_selected(), self.tgt_dd.get_selected()
        if s == INVALID_POS or t == INVALID_POS:
            return
        self.config["source_lang"] = self.src_codes[s]
        self.config["target_lang"] = self.tgt_codes[t]
        self.config.save()
        self._maybe_auto(300)

    def _on_tone_changed(self, dd, _pspec):
        idx = dd.get_selected()
        if idx == INVALID_POS or self._suppress:
            return
        self.config["tone"] = core.TONE_IDS[idx]
        self.config.save()
        self._maybe_auto(300)

    def _on_temperature_changed(self, scale):
        if self._suppress:
            return
        self.config["temperature"] = round(scale.get_value(), 1)
        self.config.save()
        self._maybe_auto(600)

    def _on_source_changed(self, buf):
        self._update_counter()
        self.speech.stop_if_reading("source")
        if not self._suppress:
            self._maybe_auto()

    def _on_target_changed(self, buf):
        self.tgt_placeholder.set_visible(buf.get_char_count() == 0)
        self.speech.stop_if_reading("target")

    def _update_counter(self):
        n = self.src_view.get_buffer().get_char_count()
        self.src_placeholder.set_visible(n == 0)
        self.count_label.set_text("1 caractere" if n == 1 else f"{n:,} caracteres".replace(",", "."))

    def _cancel_auto(self):
        if self._auto_source:
            GLib.source_remove(self._auto_source)
            self._auto_source = 0

    def _maybe_auto(self, delay=None):
        if not self.config.get("auto_translate") or self._suppress:
            return
        if self._auto_source:
            GLib.source_remove(self._auto_source)
        delay = delay or int(self.config.get("auto_delay_ms", 1200))
        self._auto_source = GLib.timeout_add(delay, self._on_auto_timeout)

    def _on_auto_timeout(self):
        self._auto_source = 0
        if buffer_text(self.src_view.get_buffer()).strip():
            self.start_translation(quiet=True)
        return GLib.SOURCE_REMOVE

    def _on_translate_clicked(self, _btn):
        if self._busy:
            self.cancel_translation()
        else:
            self.start_translation()

    def save_state(self):
        """Guarda o tamanho da janela e a configuração (ao fechar ou reiniciar)."""
        if not self.is_maximized():
            w, h = self.get_default_size()
            if w > 0 and h > 0:
                self.config["window_width"], self.config["window_height"] = w, h
        self.config.save()

    def _on_close_request(self, _win):
        self._request_id += 1  # descarta respostas pendentes
        self.speech.stop()
        self.local.shutdown()  # para o llama-server (a menos que deva continuar)
        self.save_state()
        return False

    # -- tradução -----------------------------------------------------------
    def start_translation(self, quiet=False):
        text = buffer_text(self.src_view.get_buffer())
        if not text.strip():
            if not quiet:
                self.toast("Digite um texto para traduzir")
            return
        cfg = self.config
        pid = cfg["provider"]
        if not cfg.provider_ready(pid):
            if core.PROVIDERS[pid].local:
                self.toast("Ative a IA local nas Preferências",
                           button=("Configurar", "win.local-ai"))
            else:
                self.toast(f"Configure a chave de API do {core.PROVIDERS[pid].name}",
                           button=("Configurar", "win.preferences"))
            return
        if self._busy:
            self._request_id += 1

        if core.PROVIDERS[pid].local and self.local.needs_start():
            # Primeiro inicia o llama-server (carregar o modelo leva um tempo);
            # a tradução sai sozinha quando ele ficar pronto.
            self._request_id += 1
            rid = self._request_id
            self._current_key = ""
            self._set_busy(True)
            self._set_output("")
            self.status_label.set_text(self.local.message or "Iniciando a IA local…")

            def ready():
                if rid == self._request_id:
                    self._set_busy(False)
                    self.start_translation(quiet=quiet)

            def failed(message):
                if rid == self._request_id:
                    self._set_busy(False)
                    self.status_label.set_text("A IA local não iniciou")
                    self.status_label.set_tooltip_text(message)
                    self.local.show_error(message)

            self.local.ensure_running(on_ready=ready, on_error=failed)
            return

        req = core.request_from_config(text, cfg)
        model = cfg.model(pid)
        key = core.request_key(req, pid, model, core.effective_temperature(cfg, pid, model))

        # Tradução automática nunca repete um pedido que já está no histórico
        # (mesmo texto e mesmas opções): reaproveita sem gastar tokens. O botão
        # Traduzir (quiet=False) sempre consulta a IA, para permitir refazer.
        if quiet:
            if self._busy and key == self._current_key:
                return  # o mesmo pedido já está em andamento
            cached = self.history.find(key)
            if cached:
                self._show_cached(cached, req)
                return

        self._request_id += 1
        rid = self._request_id
        self._current_key = key
        self._set_busy(True)
        self._set_output("")
        where = core.PROVIDERS[pid].name
        if core.PROVIDERS[pid].local:
            where += f" ({model})"
        self.status_label.set_text(f"Traduzindo com {where}…")
        threading.Thread(target=self._worker, args=(rid, req, pid, model, key),
                         daemon=True).start()

    def _show_cached(self, item, req):
        """Mostra uma tradução do histórico no lugar de uma requisição nova."""
        self._request_id += 1  # descarta respostas pendentes
        self._set_busy(False)
        self._set_output(item.get("translation", ""))
        self._last_result = self._result_from_history(item)
        self._detected = (req.text, item.get("detected"))
        target = item.get("target") or req.target
        detected = item.get("detected")
        parts = [f"{core.lang_name(detected)} (detectado)"] if req.source == core.AUTO and detected \
            else ([core.lang_name(req.source)] if req.source != core.AUTO else [])
        arrow = " → ".join(parts + [core.lang_name(target)])
        self.status_label.set_text(f"{arrow} · do histórico, sem nova requisição")
        self.status_label.set_tooltip_text(
            "Esta tradução já tinha sido feita com o mesmo texto e as mesmas opções.\n"
            "Clique em Traduzir para pedir uma nova versão à IA.")

    @staticmethod
    def _result_from_history(item):
        return core.TranslationResult(
            text=item.get("translation", ""), detected=item.get("detected"),
            target_used=item.get("target") or "", provider=item.get("provider") or "",
            model=item.get("model") or "", elapsed=0.0)

    def _worker(self, rid, req, pid, model, key=""):
        def on_text(chunk, _parser):
            GLib.idle_add(self._on_chunk, rid, chunk)

        try:
            result = core.translate(req, self.config, pid, model, on_text=on_text,
                                    is_cancelled=lambda: rid != self._request_id)
        except core.Cancelled:
            return
        except core.LocalServerDown as exc:
            GLib.idle_add(self._on_local_down, rid, str(exc))
            return
        except core.ApiError as exc:
            GLib.idle_add(self._on_error, rid, str(exc))
            return
        except Exception as exc:  # nunca deixar a interface travada
            traceback.print_exc()
            GLib.idle_add(self._on_error, rid, f"Erro inesperado: {exc}")
            return
        GLib.idle_add(self._on_done, rid, req, result, key)

    def _on_chunk(self, rid, chunk):
        if rid == self._request_id:
            buf = self.tgt_view.get_buffer()
            buf.insert(buf.get_end_iter(), chunk)
        return GLib.SOURCE_REMOVE

    def _on_done(self, rid, req, result, key=""):
        if rid != self._request_id:
            return GLib.SOURCE_REMOVE
        self._set_busy(False)
        self._local_retried = False
        self._last_result = result
        self._detected = (req.text, result.detected)
        if not result.text:
            self._set_output("")
            self.status_label.set_text("O modelo devolveu uma resposta vazia")
            return GLib.SOURCE_REMOVE
        if buffer_text(self.tgt_view.get_buffer()) != result.text:
            self._set_output(result.text)

        parts = []
        if req.source == core.AUTO and result.detected:
            parts.append(f"{core.lang_name(result.detected)} (detectado)")
        elif req.source != core.AUTO:
            parts.append(core.lang_name(req.source))
        arrow = " → ".join(parts + [core.lang_name(result.target_used)])
        status = f"{arrow} · {result.elapsed:.1f}s"
        if result.speed:
            status += f" · {result.speed}"
        if result.target_used != req.target:
            status = f"Texto já estava em {core.lang_name(req.target)}: {status}"
        self.status_label.set_text(status)
        where = f"{core.PROVIDERS[result.provider].name} · {result.model}"
        if core.PROVIDERS[result.provider].local:
            from core import local_llm
            if local_llm.SERVER.running:   # mede de novo (VRAM do processo agora)
                self.local.summary = local_llm.load_summary()
        summary = getattr(self.local, "summary", None)
        if core.PROVIDERS[result.provider].local and summary is not None:
            where += f"\n{summary.text}"
        self.status_label.set_tooltip_text(f"{status}\n{where}")
        if core.PROVIDERS[result.provider].local and result.timings:
            t = result.timings
            print(f"[{core.APP_NAME}] IA local: {t.get('predicted_n', '?')} tokens gerados "
                  f"em {result.elapsed:.1f}s ({result.speed})"
                  + (f" · {summary.short}" if summary is not None else ""), flush=True)

        if self.config.get("history_enabled", True):
            self.history.add(provider=result.provider, model=result.model, source=req.source,
                             detected=result.detected, target=result.target_used,
                             text=req.text, translation=result.text, tone=req.tone,
                             key=key)
        return GLib.SOURCE_REMOVE

    def _on_error(self, rid, message):
        if rid != self._request_id:
            return GLib.SOURCE_REMOVE
        self._set_busy(False)
        self.status_label.set_text("Falha na tradução")
        self.status_label.set_tooltip_text(message)
        if "chave" in message.lower():
            self.toast(message, button=("Configurar", "win.preferences"), timeout=8)
        else:
            self.toast(message, timeout=8)
        return GLib.SOURCE_REMOVE

    def _on_local_down(self, rid, message):
        """O servidor local sumiu (parou, travou ou foi fechado): marca como
        parado; no modo gerenciado, a próxima tradução o inicia de novo."""
        self.local.mark_down()
        if rid != self._request_id:
            return GLib.SOURCE_REMOVE
        if self.config.local_managed() and not self._local_retried:
            self._local_retried = True   # uma tentativa só, para não entrar em laço
            self._set_busy(False)
            self.status_label.set_text("A IA local parou; reiniciando…")
            self.start_translation()
            return GLib.SOURCE_REMOVE
        return self._on_error(rid, message)

    def _on_local_state(self, ctrl):
        """Mostra o progresso do início da IA local abaixo da tradução."""
        if self._busy and ctrl.state == "starting" and ctrl.message:
            self.status_label.set_text(ctrl.message)

    def cancel_translation(self):
        if not self._busy:
            return
        if self.local.state == "starting":
            self.local.cancel_start()
        self._request_id += 1
        self._set_busy(False)
        self.status_label.set_text("Tradução cancelada")

    def _set_busy(self, busy):
        self._busy = busy
        self.spinner.set_visible(busy)
        if busy:
            self.spinner.start()
            self.translate_btn.set_label("Cancelar")
            self.translate_btn.remove_css_class("suggested-action")
            self.translate_btn.add_css_class("destructive-action")
        else:
            self.spinner.stop()
            self.translate_btn.set_label("Traduzir")
            self.translate_btn.remove_css_class("destructive-action")
            self.translate_btn.add_css_class("suggested-action")
        self.update_cancel_action()

    def update_cancel_action(self):
        """Esc vale enquanto há tradução em andamento ou leitura em voz alta."""
        action = self._actions.get("cancel")
        if action is not None:
            action.set_enabled(self._busy or self.speech.active is not None)

    def _on_escape(self):
        if self._busy:
            self.cancel_translation()
        else:
            self.speech.stop()

    def _set_output(self, text):
        self.tgt_view.get_buffer().set_text(text)

    # -- ações --------------------------------------------------------------
    def set_input_text(self, text, translate=False):
        self._suppress = True
        try:
            self.src_view.get_buffer().set_text(text)
        finally:
            self._suppress = False
        self._cancel_auto()  # a tradução (se pedida) sai logo abaixo, uma vez só
        self._update_counter()
        if translate:
            self.start_translation()

    def swap_languages(self):
        cfg = self.config
        src, tgt = cfg["source_lang"], cfg["target_lang"]
        last = self._last_result
        new_src = last.target_used if last and last.target_used in self.tgt_codes else tgt
        if src == core.AUTO:
            detected = last.detected if last else None
            if detected in self.tgt_codes and detected != new_src:
                new_tgt = detected
            elif core.is_portuguese(new_src):
                new_tgt = cfg.get("secondary_lang", "en")
            else:
                new_tgt = cfg.get("pt_variant", "pt-BR")
        else:
            new_tgt = src
        if new_tgt == new_src:  # nunca deixar origem e destino iguais
            new_tgt = (cfg.get("secondary_lang", "en") if core.is_portuguese(new_src)
                       else cfg.get("pt_variant", "pt-BR"))

        src_text = buffer_text(self.src_view.get_buffer())
        out_text = buffer_text(self.tgt_view.get_buffer())
        self.cancel_translation()
        self._suppress = True
        try:
            self.set_languages(new_src, new_tgt)
            if out_text.strip():
                self.src_view.get_buffer().set_text(out_text)
                self._set_output(src_text)
        finally:
            self._suppress = False
        cfg["source_lang"], cfg["target_lang"] = self.src_codes[self.src_dd.get_selected()], \
            self.tgt_codes[self.tgt_dd.get_selected()]
        cfg.save()
        self._last_result = None
        self._detected = ("", None)
        self.status_label.set_text("")
        if out_text.strip():
            # Os textos só trocaram de lugar: a "tradução" já está pronta.
            self._cancel_auto()
            self._update_counter()
        else:
            self._on_source_changed(self.src_view.get_buffer())

    def copy_source(self):
        text = buffer_text(self.src_view.get_buffer()).strip()
        if not text:
            self.toast("Não há texto para copiar")
            return
        self.get_clipboard().set(text)
        self.toast("Texto original copiado")

    def copy_translation(self):
        text = buffer_text(self.tgt_view.get_buffer()).strip()
        if not text:
            self.toast("Não há tradução para copiar")
            return
        self.get_clipboard().set(text)
        self.toast("Tradução copiada")

    def clear_texts(self):
        self.cancel_translation()
        self._suppress = True
        try:
            self.src_view.get_buffer().set_text("")
            self._set_output("")
        finally:
            self._suppress = False
        self._on_source_changed(self.src_view.get_buffer())
        self.status_label.set_text("")
        self._last_result = None
        self._detected = ("", None)
        self.src_view.grab_focus()

    # -- leitura em voz alta ----------------------------------------------------
    def speech_source(self, pane):
        """Texto de um balão e o idioma dele, para a leitura em voz alta."""
        cfg = self.config
        if pane == "target":
            text = buffer_text(self.tgt_view.get_buffer())
            last = self._last_result
            lang = (last.target_used if last and last.target_used else None) \
                or cfg.get("target_lang", "pt-BR")
            return text, lang
        text = buffer_text(self.src_view.get_buffer())
        lang = cfg.get("source_lang", core.AUTO)
        if lang == core.AUTO:
            known_text, detected = self._detected
            if detected and detected != core.AUTO and known_text.strip() == text.strip():
                lang = detected  # a IA já disse o idioma deste texto
            else:
                lang = tts.guess_language(text, cfg.get("pt_variant", "pt-BR"))
        return text, lang

    # -- atualizações ---------------------------------------------------------
    def show_update_banner(self, version):
        if self.update_banner:
            self.update_banner.set_title(f"A versão {version} do {core.APP_NAME} está disponível")
            self.update_banner.set_revealed(True)
        else:
            self.toast(f"Nova versão {version} disponível",
                       button=("Ver novidades", "win.show-update"), timeout=10)

    def hide_update_banner(self):
        if self.update_banner:
            self.update_banner.set_revealed(False)

    def clear_history(self):
        self.history.clear()
        self.toast("Histórico apagado")

    def toast(self, title, button=None, timeout=3, on_click=None):
        """Mostra um aviso. button=(rótulo, ação) ou on_click=(rótulo, função)."""
        toast = Adw.Toast(title=GLib.markup_escape_text(title), timeout=timeout)
        if button:
            toast.set_button_label(button[0])
            toast.set_action_name(button[1])
        elif on_click:
            toast.set_button_label(on_click[0])
            toast.connect("button-clicked", lambda t: (t.dismiss(), on_click[1]()))
        self.toasts.add_toast(toast)
        return toast

    def show_preferences(self, focus=None):
        PreferencesDialog(self, focus=focus).present_for(self)

    def show_shortcuts(self):
        body = "\n".join(f"<b>{GLib.markup_escape_text(k)}</b>   {GLib.markup_escape_text(v)}"
                         for k, v in SHORTCUTS)
        show_message(self, "Atalhos de teclado", body, markup=True)

    def show_about(self):
        kwargs = dict(
            application_name=core.APP_NAME,
            application_icon=core.APP_ID,
            version=updater.current_version(),
            developer_name="Narayan Lima da Silva",
            license_type=Gtk.License.GPL_3_0,
            website=core.REPO_URL,
            issue_url=f"{core.REPO_URL}/issues",
            comments="Tradutor com inteligência artificial focado no português: "
                     "traduz de qualquer idioma para o português e do português para "
                     "outros idiomas, usando OpenRouter, Maritaca AI ou uma IA local "
                     "(llama.cpp, Ollama).",
        )
        if hasattr(Adw, "AboutDialog"):
            Adw.AboutDialog(**kwargs).present(self)
        else:
            Adw.AboutWindow(transient_for=self, **kwargs).present()

    # -- histórico ----------------------------------------------------------
    def _refresh_history(self, _popover=None):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                      margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
        head = Gtk.Box(spacing=6)
        title = Gtk.Label(label="Histórico", xalign=0, hexpand=True)
        title.add_css_class("heading")
        head.append(title)
        items = self.history.items
        if items:
            trash = icon_button("user-trash-symbolic", "Apagar histórico")
            trash.connect("clicked", lambda _b: (self.clear_history(), self._refresh_history()))
            head.append(trash)
        box.append(head)

        if not self.config.get("history_enabled", True) and not items:
            msg = "O histórico está desativado nas Preferências."
        elif not items:
            msg = "Nenhuma tradução ainda."
        else:
            msg = None
        if msg:
            label = Gtk.Label(label=msg, margin_top=24, margin_bottom=24,
                              margin_start=24, margin_end=24)
            label.add_css_class("dim-label")
            box.append(label)
        else:
            listbox = Gtk.ListBox(activate_on_single_click=True)
            listbox.add_css_class("navigation-sidebar")
            for item in items[:100]:
                listbox.append(self._history_row(item))
            listbox.connect("row-activated", self._on_history_activated)
            scrolled = Gtk.ScrolledWindow(child=listbox, min_content_width=380,
                                          max_content_height=440, propagate_natural_height=True)
            scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            box.append(scrolled)
        self.history_popover.set_child(box)

    def _history_row(self, item):
        row = Gtk.ListBoxRow()
        row.item = item
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                       margin_top=4, margin_bottom=4)
        src = item.get("detected") or item.get("source")
        when = datetime.fromtimestamp(item.get("ts", 0)).strftime("%d/%m %H:%M")
        parts = [f"{core.lang_name(src)} → {core.lang_name(item.get('target'))}"]
        tone = item.get("tone")
        if tone in core.TONE_IDS and tone != "neutral":   # "Padrão" não precisa aparecer
            parts.append(core.TONES[core.TONE_IDS.index(tone)][1])
        parts.append(when)
        meta = Gtk.Label(label=" · ".join(parts), xalign=0)
        meta.add_css_class("dim-label")
        meta.add_css_class("br-history-meta")
        text = Gtk.Label(label=" ".join(item.get("text", "").split()), xalign=0,
                         ellipsize=Pango.EllipsizeMode.END, max_width_chars=48)
        trans = Gtk.Label(label=" ".join(item.get("translation", "").split()), xalign=0,
                          ellipsize=Pango.EllipsizeMode.END, max_width_chars=48)
        trans.add_css_class("dim-label")
        for w in (meta, text, trans):
            vbox.append(w)
        row.set_child(vbox)
        return row

    def _on_history_activated(self, _lb, row):
        item = row.item
        self.cancel_translation()
        self._cancel_auto()
        # Traduções antigas (de antes de o tom ser gravado) não têm o campo:
        # nesse caso o tom atual fica como está.
        tone = item.get("tone")
        if tone not in core.TONE_IDS:
            tone = None
        self._suppress = True
        try:
            self.set_languages(item.get("source"), item.get("target"))
            if tone is not None:
                self.tone_dd.set_selected(core.TONE_IDS.index(tone))
            self.src_view.get_buffer().set_text(item.get("text", ""))
            self._set_output(item.get("translation", ""))
        finally:
            self._suppress = False
        # Grava idiomas e tom e atualiza o contador SEM agendar tradução: o
        # resultado já está na tela, e uma nova requisição custaria tokens.
        s, t = self.src_dd.get_selected(), self.tgt_dd.get_selected()
        if s != INVALID_POS and t != INVALID_POS:
            self.config["source_lang"] = self.src_codes[s]
            self.config["target_lang"] = self.tgt_codes[t]
        if tone is not None:
            self.config["tone"] = tone
        self.config.save()
        self._update_counter()
        self.status_label.set_text("Restaurado do histórico · sem nova requisição")
        self.status_label.set_tooltip_text("Clique em Traduzir para pedir uma nova versão à IA.")
        self._last_result = self._result_from_history(item)
        self._detected = (item.get("text", ""), item.get("detected"))
        self.history_popover.popdown()
