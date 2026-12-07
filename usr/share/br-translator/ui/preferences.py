# -*- coding: utf-8 -*-
"""
Diálogo de Preferências.

As alterações ficam num rascunho e só valem ao clicar em **Salvar** (o botão
só acende quando algo mudou). Fechar com alterações pendentes pergunta se o
usuário quer salvar ou descartar. Ações imediatas (apagar histórico,
verificar atualizações, atualizar a lista de modelos) continuam imediatas.

Tom, temperatura e modelo ficam na janela principal, porque mudam conforme o
texto e o modelo usados.

O grupo "Leitura em voz alta" configura o Piper (texto para fala local): onde
está o programa, a velocidade, a voz de cada idioma e o download de vozes.

O grupo "IA local" (ui/local_ai.py) liga a tradução no próprio computador
(llama.cpp gerenciado ou Ollama/LM Studio), baixa modelos e mostra se o
hardware dá conta.
"""

import os
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

import core  # noqa: E402
from core import secret_store, tts, updater  # noqa: E402

from . import compositor, debug  # noqa: E402
from .local_ai import LocalPreferencesGroup  # noqa: E402
from .model_updates import format_refreshed  # noqa: E402
from .speech import show_install_help  # noqa: E402
from .utils import (  # noqa: E402
    OPACITY_MAX,
    OPACITY_MIN,
    apply_window_opacity,
    make_dropdown,
    new_alert,
    normalize_opacity,
    open_uri,
    present_alert,
)

_HAS_DIALOG = hasattr(Adw, "Dialog")  # libadwaita >= 1.5
_Base = Adw.Dialog if _HAS_DIALOG else Adw.Window


class PreferencesDialog(_Base):
    def __init__(self, window: Adw.ApplicationWindow, focus=None):
        super().__init__()
        self.win = window
        self.cfg = window.config
        self._draft = {}          # chave da configuração -> novo valor
        self._pending_keys = {}   # provedor -> nova chave de API
        self._closing = False

        self.set_title("Preferências")
        if _HAS_DIALOG:
            self.set_content_width(640)
            self.set_content_height(760)
        else:
            self.set_transient_for(window)
            self.set_modal(True)
            self.set_default_size(640, 760)

        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        cancel = Gtk.Button(label="Cancelar")
        cancel.connect("clicked", lambda _b: self._request_close())
        self.save_btn = Gtk.Button(label="Salvar", sensitive=False,
                                   tooltip_text="Salvar as alterações (Ctrl+S)")
        self.save_btn.add_css_class("suggested-action")
        self.save_btn.connect("clicked", lambda _b: self.save())
        header.pack_start(cancel)
        header.pack_end(self.save_btn)

        page = Adw.PreferencesPage()
        page.add(self._translation_group())
        # IA local logo no começo: é uma forma de traduzir, como os provedores.
        self._local = LocalPreferencesGroup(self)
        page.add(self._local.group)
        page.add(self._appearance_group())
        page.add(self._speech_group())
        for pid in core.REMOTE_PROVIDER_IDS:
            page.add(self._provider_group(pid))
        page.add(self._history_group())
        page.add(self._updates_group())

        view = Adw.ToolbarView(content=page)
        view.add_top_bar(header)

        # Ctrl+S salva.
        shortcut = Gtk.ShortcutController(scope=Gtk.ShortcutScope.MANAGED)
        shortcut.add_shortcut(Gtk.Shortcut.new(
            Gtk.ShortcutTrigger.parse_string("<Control>s"),
            Gtk.CallbackAction.new(lambda *_: (self.save() if self._dirty else None, True)[1])))
        view.add_controller(shortcut)

        if focus == "local":
            # Rola até o grupo e põe o foco em "Usar IA local".
            self.connect("map", lambda *_: GLib.idle_add(self._local.focus))

        if _HAS_DIALOG:
            self.set_child(view)
            self.connect("close-attempt", lambda *_: self._confirm_discard())
            self.connect("closed", lambda *_: self._local.dispose())
        else:
            self.set_content(view)
            self.connect("close-request", self._on_window_close_request)

    def present_for(self, parent):
        if _HAS_DIALOG:
            self.present(parent)
        else:
            self.present()

    # -- rascunho --------------------------------------------------------------
    @property
    def _dirty(self) -> bool:
        return bool(self._draft or self._pending_keys)

    def _set(self, key, value):
        if value == self.cfg.get(key):
            self._draft.pop(key, None)
        else:
            self._draft[key] = value
        self._update_dirty()

    def _value(self, key):
        """Valor atual de uma preferência, considerando o rascunho."""
        return self._draft.get(key, self.cfg.get(key))

    def _set_key(self, pid, value):
        value = (value or "").strip()
        if value == self.cfg.stored_api_key(pid):
            self._pending_keys.pop(pid, None)
        else:
            self._pending_keys[pid] = value
        self._update_dirty()

    def _update_dirty(self):
        dirty = self._dirty
        self.save_btn.set_sensitive(dirty)
        if _HAS_DIALOG:
            self.set_can_close(not dirty)  # com alterações, Esc pergunta antes

    # -- salvar / fechar -------------------------------------------------------
    def save(self):
        changed_keys = list(self._pending_keys)
        failed = [core.PROVIDERS[pid].name for pid, value in self._pending_keys.items()
                  if not self.cfg.set_api_key(pid, value)]
        if failed:
            path = secret_store.secrets_path(self.cfg.config_dir)
            self.win.toast(f"Não foi possível salvar a chave de API ({', '.join(failed)}) "
                           f"em {path}", timeout=8)
            return
        local_keys = [k for k in self._draft if k.startswith("local_")]
        self.cfg.update(self._draft)
        self.cfg.save()
        tts.invalidate_voices()  # a pasta de vozes pode ter mudado
        self._draft.clear()
        self._pending_keys.clear()
        self._update_dirty()
        self.win.sync_from_config()
        local_toast = self.win.local.on_settings_changed(local_keys)  # reinicia/para o servidor

        # Chave nova: baixa já a lista de modelos daquele provedor.
        refresh = [pid for pid in changed_keys if self.cfg.api_key(pid)]
        if refresh:
            self.win.models.refresh(manual=False, providers=refresh, recommendations=False)

        if not local_toast:
            self.win.toast("Preferências salvas")
        self._force_close()

    def _force_close(self):
        self._closing = True
        self._local.dispose()
        # Desfaz a pré-visualização se a mudança foi descartada (após salvar,
        # a configuração já tem o valor novo e nada muda).
        apply_window_opacity(self.cfg.get("window_opacity", OPACITY_MAX))
        if _HAS_DIALOG:
            self.force_close()
        else:
            self.close()

    def _request_close(self):
        if self._dirty:
            self._confirm_discard()
        else:
            self._force_close()

    def _on_window_close_request(self, _win):
        if self._closing or not self._dirty:
            return False
        self._confirm_discard()
        return True

    def _confirm_discard(self):
        dialog = new_alert(self.win, "Salvar as alterações?",
                           "Você mudou preferências que ainda não foram salvas.")
        dialog.add_response("cancel", "Continuar editando")
        dialog.add_response("discard", "Descartar")
        dialog.add_response("save", "Salvar")
        dialog.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")
        dialog.set_close_response("cancel")

        def on_response(_d, response):
            if response == "save":
                self.save()
            elif response == "discard":
                self._force_close()

        dialog.connect("response", on_response)
        present_alert(dialog, self)

    # -- grupos ----------------------------------------------------------------
    def _combo(self, title, labels, selected, on_change, subtitle=None) -> Adw.ComboRow:
        row = Adw.ComboRow(title=title, model=Gtk.StringList.new(labels))
        if subtitle:
            row.set_subtitle(subtitle)
        row.set_selected(max(0, selected))
        row.connect("notify::selected", lambda r, _p: on_change(r.get_selected()))
        return row

    def _translation_group(self):
        cfg = self.cfg
        group = Adw.PreferencesGroup(
            title="Tradução",
            description="Modelo, tom e temperatura ficam na janela principal.")

        pt_codes = ["pt-BR", "pt-PT"]
        group.add(self._combo(
            "Português preferido", [core.lang_name(c) for c in pt_codes],
            pt_codes.index(cfg["pt_variant"]) if cfg["pt_variant"] in pt_codes else 0,
            lambda i: self._set("pt_variant", pt_codes[i]),
            subtitle="Usado com “Detectar idioma” quando o texto já está no idioma de destino"))

        other = [c for c, _n, _p in core.LANGUAGES if not core.is_portuguese(c)]
        sec = cfg["secondary_lang"] if cfg["secondary_lang"] in other else "en"
        row = self._combo(
            "Texto já em português vira", [core.lang_name(c) for c in other], other.index(sec),
            lambda i: self._set("secondary_lang", other[i]),
            subtitle="Com “Detectar idioma” e destino em português")
        if hasattr(row, "set_enable_search"):  # libadwaita >= 1.4
            row.set_expression(Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
            row.set_enable_search(True)
        group.add(row)

        auto = Adw.SwitchRow(title="Traduzir automaticamente ao digitar",
                             subtitle="Faz uma requisição após uma pausa na digitação")
        auto.set_active(bool(cfg.get("auto_translate")))
        auto.connect("notify::active", lambda r, _p: self._set("auto_translate", r.get_active()))
        group.add(auto)

        stream = Adw.SwitchRow(title="Mostrar a tradução enquanto é gerada")
        stream.set_active(bool(cfg.get("stream", True)))
        stream.connect("notify::active", lambda r, _p: self._set("stream", r.get_active()))
        group.add(stream)

        extra = Adw.EntryRow(title="Instruções extras (ex.: manter termos técnicos em inglês)")
        extra.set_text(cfg.get("custom_instructions", ""))
        extra.connect("changed", lambda r: self._set("custom_instructions", r.get_text()))
        group.add(extra)
        return group

    def _appearance_group(self):
        group = Adw.PreferencesGroup(
            title="Aparência",
            description="A transparência depende do compositor do sistema "
                        "(Wayland, KWin, Mutter, Niri e outros).")
        row = Adw.ActionRow(title="Opacidade do fundo",
                            subtitle="Só o fundo da janela; balões de texto e menus "
                                     "continuam sólidos")
        adj = Gtk.Adjustment(value=normalize_opacity(self.cfg.get("window_opacity")),
                             lower=OPACITY_MIN, upper=OPACITY_MAX,
                             step_increment=1, page_increment=5)
        scale = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, adjustment=adj,
                          digits=0, draw_value=True, value_pos=Gtk.PositionType.RIGHT,
                          valign=Gtk.Align.CENTER)
        scale.set_size_request(220, -1)
        scale.set_round_digits(0)
        scale.add_mark(OPACITY_MAX, Gtk.PositionType.BOTTOM, None)
        if hasattr(scale, "set_format_value_func"):
            scale.set_format_value_func(lambda _s, value, *_a: f"{int(round(value))}%")

        def on_change(s):
            value = normalize_opacity(s.get_value())
            self._set("window_opacity", value)
            apply_window_opacity(value)  # pré-visualização na janela principal

        scale.connect("value-changed", on_change)
        row.add_suffix(scale)
        group.add(row)
        if compositor.is_niri():
            group.add(self._niri_row())
        return group

    def _niri_row(self):
        """No Niri o fundo translúcido mostra o retângulo do focus ring (cinza)
        em vez do papel de parede, até existir a regra de janela certa."""
        row = Adw.ActionRow(title="Transparência no Niri")
        if hasattr(row, "set_subtitle_lines"):
            row.set_subtitle_lines(0)  # sem cortar o texto explicativo
        fix_btn = Gtk.Button(label="Corrigir", valign=Gtk.Align.CENTER,
                             tooltip_text="Adiciona a regra draw-border-with-background "
                                          "false à configuração do Niri (com backup)")
        fix_btn.add_css_class("suggested-action")
        copy_btn = Gtk.Button(icon_name="edit-copy-symbolic", valign=Gtk.Align.CENTER,
                              tooltip_text="Copiar a regra para colar na configuração do Niri")
        copy_btn.add_css_class("flat")
        row.add_suffix(fix_btn)
        row.add_suffix(copy_btn)

        def refresh():
            state = compositor.niri_rule_state()
            debug.log(f"Preferências: regra do Niri = {state} ({compositor.niri_config_path()})")
            if state == compositor.APPLIED:
                row.set_subtitle("Regra ativa: o fundo mostra o papel de parede")
                fix_btn.set_visible(False)
            else:
                row.set_subtitle("O Niri desenha o focus ring atrás da janela, por isso o "
                                 "fundo fica cinza. “Corrigir” adiciona uma regra à "
                                 "configuração do Niri.")
                fix_btn.set_visible(state == compositor.MISSING)
                if state == compositor.MISSING:
                    target = compositor.niri_rule_target()[0]
                    fix_btn.set_tooltip_text(
                        "Adiciona a regra draw-border-with-background false em "
                        f"{target.name} (com backup e validação do Niri)")

        def on_copy(_b):
            self.get_clipboard().set(compositor.NIRI_RULE)
            self.win.toast(f"Regra copiada: cole em {compositor.niri_rule_target()[0].name}")

        def on_fix(_b):
            fix_btn.set_sensitive(False)

            def work():
                ok, msg = compositor.apply_niri_rule()
                GLib.idle_add(done, ok, msg)

            def done(ok, msg):
                fix_btn.set_sensitive(True)
                refresh()
                self.win.toast(msg, timeout=6 if ok else 10)
                return GLib.SOURCE_REMOVE

            threading.Thread(target=work, daemon=True, name="niri-fix").start()

        copy_btn.connect("clicked", on_copy)
        fix_btn.connect("clicked", on_fix)
        refresh()
        return row

    def _speech_group(self):
        group = Adw.PreferencesGroup(
            title="Leitura em voz alta",
            description="Os botões “Ouvir” leem os textos com o Piper, no próprio "
                        "computador: o texto não sai daqui.")

        # Situação do Piper e do tocador (a busca roda fora da interface).
        self.piper_row = Adw.ActionRow(title="Piper", subtitle="Procurando…")
        self.piper_help = Gtk.Button(label="Como instalar", valign=Gtk.Align.CENTER,
                                     visible=False)
        self.piper_help.connect("clicked", lambda _b: show_install_help(self))
        self.piper_row.add_suffix(self.piper_help)
        group.add(self.piper_row)

        path_row = Adw.EntryRow(title="Programa do Piper (vazio: procurar sozinho)",
                                show_apply_button=True)
        path_row.set_text(self.cfg.get("tts_piper_path", ""))
        path_row.connect("changed", lambda r: self._set("tts_piper_path", r.get_text().strip()))
        path_row.connect("apply", lambda r: self._check_piper(r.get_text().strip()))
        group.add(path_row)
        self._check_piper(self.cfg.get("tts_piper_path", ""))

        speed_row = Adw.ActionRow(title="Velocidade da fala")
        adj = Gtk.Adjustment(value=float(self.cfg.get("tts_speed", tts.SPEED_DEFAULT)),
                             lower=tts.SPEED_MIN, upper=tts.SPEED_MAX,
                             step_increment=0.1, page_increment=0.25)
        speed = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, adjustment=adj,
                          digits=1, draw_value=True, value_pos=Gtk.PositionType.RIGHT,
                          valign=Gtk.Align.CENTER)
        speed.set_size_request(220, -1)
        speed.set_round_digits(1)
        speed.add_mark(tts.SPEED_DEFAULT, Gtk.PositionType.BOTTOM, None)
        if hasattr(speed, "set_format_value_func"):
            speed.set_format_value_func(
                lambda _s, value, *_a: f"{value:.1f}×".replace(".", ","))
        speed.connect("value-changed",
                      lambda s: self._set("tts_speed", round(s.get_value(), 1)))
        speed_row.add_suffix(speed)
        group.add(speed_row)

        self.voices_row = Adw.ExpanderRow(title="Vozes instaladas")
        self._voice_rows = []
        group.add(self.voices_row)
        self._fill_voices()

        dir_row = Adw.EntryRow(title="Pasta extra de vozes (opcional)", show_apply_button=True)
        dir_row.set_text(self.cfg.get("tts_voices_dir", ""))
        dir_row.connect("changed", lambda r: self._set("tts_voices_dir", r.get_text().strip()))
        dir_row.connect("apply", lambda _r: self._fill_voices())
        group.add(dir_row)

        # Baixar uma voz do repositório oficial do Piper.
        codes = [c for c, _n, _p in core.LANGUAGES]
        download = Adw.ActionRow(title="Baixar uma voz",
                                 subtitle="Do repositório oficial do Piper (rhasspy/piper-voices)")
        lang_dd = make_dropdown([core.lang_name(c) for c in codes], "Idioma da voz",
                                searchable=True)
        pt = self.cfg.get("pt_variant", "pt-BR")
        lang_dd.set_selected(codes.index(pt) if pt in codes else 0)
        lang_dd.set_valign(Gtk.Align.CENTER)
        get_btn = Gtk.Button(label="Baixar", valign=Gtk.Align.CENTER)
        get_btn.connect("clicked", lambda _b: self.win.speech.download_voice(
            codes[max(0, lang_dd.get_selected())], parent=self, on_done=self._fill_voices))
        folder_btn = Gtk.Button(icon_name="folder-open-symbolic", valign=Gtk.Align.CENTER,
                                tooltip_text="Abrir a pasta das vozes baixadas")
        folder_btn.add_css_class("flat")
        folder_btn.connect("clicked", lambda _b: self._open_voices_dir())
        download.add_suffix(lang_dd)
        download.add_suffix(get_btn)
        download.add_suffix(folder_btn)
        group.add(download)
        return group

    def _check_piper(self, path):
        self.piper_row.set_subtitle("Procurando…")
        self.piper_help.set_visible(False)

        def work():
            info = tts.find_piper(path, refresh=True)
            player = tts.find_player(22050)
            GLib.idle_add(show, info, player)

        def show(info, player):
            if info is None:
                where = f" em “{path}”" if path else ""
                self.piper_row.set_subtitle(f"Não encontrado{where}: {tts.piper_install_short()}")
                self.piper_help.set_visible(True)
            elif player is None:
                self.piper_row.set_subtitle(f"{info.display} · nenhum tocador de áudio "
                                            "(instale pulseaudio-utils ou alsa-utils)")
                self.piper_help.set_visible(True)
            else:
                self.piper_row.set_subtitle(
                    f"{info.display} · som pelo {os.path.basename(player[0])}")
            return GLib.SOURCE_REMOVE

        threading.Thread(target=work, daemon=True, name="piper-check").start()

    def _open_voices_dir(self):
        try:
            tts.VOICES_DIR.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.win.toast(f"Não foi possível criar {tts.VOICES_DIR}: {exc}")
            return
        open_uri(self.win, tts.VOICES_DIR.as_uri())

    @staticmethod
    def _voice_language(code, voice):
        for app_code, _n, _p in core.LANGUAGES:
            if tts.piper_code(app_code) == code:
                return core.lang_name(app_code)
        return voice.language or code

    def _fill_voices(self):
        """(Re)monta a lista de vozes instaladas, agrupadas por idioma."""
        for row in self._voice_rows:
            self.voices_row.remove(row)
        self._voice_rows = []
        voices = tts.list_voices(self._value("tts_voices_dir") or "", refresh=True)
        by_code = {}
        for voice in voices:
            by_code.setdefault(voice.code, []).append(voice)

        n = len(voices)
        if n == 0:
            self.voices_row.set_subtitle("Nenhuma voz encontrada: baixe uma abaixo")
            hint = Adw.ActionRow(title="Nenhuma voz do Piper encontrada",
                                 subtitle=f"Procurei em {tts.VOICES_DIR} e nas pastas "
                                          "padrão do Piper")
            self._voice_rows.append(hint)
            self.voices_row.add_row(hint)
            return
        self.voices_row.set_subtitle("1 voz encontrada" if n == 1 else f"{n} vozes encontradas")

        prefs = self._value("tts_voices") or {}
        for code in sorted(by_code, key=lambda c: self._voice_language(c, by_code[c][0])):
            options = sorted(by_code[code], key=tts.Voice.rank)
            title = self._voice_language(code, options[0])
            if len(options) == 1:
                row = Adw.ActionRow(title=title, subtitle=options[0].label)
                row.set_tooltip_text(str(options[0].model))
            else:
                ids = [v.id for v in options]
                current = prefs.get(code)
                row = self._combo(title, [v.label for v in options],
                                  ids.index(current) if current in ids else 0,
                                  lambda i, c=code, ids=ids: self._set_voice(c, ids[i]),
                                  subtitle=code)
            self._voice_rows.append(row)
            self.voices_row.add_row(row)

    def _set_voice(self, code, voice_id):
        prefs = dict(self._value("tts_voices") or {})
        prefs[code] = voice_id
        self._set("tts_voices", prefs)

    def _provider_group(self, pid):
        prov = core.PROVIDERS[pid]
        group = Adw.PreferencesGroup(title=prov.name)
        desc = "A chave fica em secrets.json, separada das outras configurações."
        if os.environ.get(prov.key_env):
            desc += (f" A variável {prov.key_env} está definida e será usada "
                     "se o campo da chave ficar vazio.")
        group.set_description(desc)

        key_row = Adw.PasswordEntryRow(title="Chave de API")
        key_row.set_text(self.cfg.stored_api_key(pid))
        key_row.connect("changed", lambda r: self._set_key(pid, r.get_text()))
        group.add(key_row)

        link = Adw.ActionRow(title="Obter chave de API", subtitle=prov.keys_url, activatable=True)
        link.add_suffix(Gtk.Image(icon_name="adw-external-link-symbolic"))
        link.connect("activated", lambda _r: open_uri(self.win, prov.keys_url))
        group.add(link)
        return group

    def _history_group(self):
        group = Adw.PreferencesGroup(title="Histórico")
        row = Adw.SwitchRow(title="Salvar histórico de traduções",
                            subtitle="Guardado apenas neste computador")
        row.set_active(bool(self.cfg.get("history_enabled", True)))
        row.connect("notify::active", lambda r, _p: self._set("history_enabled", r.get_active()))
        group.add(row)

        clear = Adw.ActionRow(title="Apagar histórico", subtitle="Acontece na hora")
        btn = Gtk.Button(label="Apagar", valign=Gtk.Align.CENTER)
        btn.add_css_class("destructive-action")
        btn.connect("clicked", lambda _b: self.win.clear_history())
        clear.add_suffix(btn)
        group.add(clear)
        return group

    def _updates_group(self):
        group = Adw.PreferencesGroup(title="Atualizações")

        row = Adw.SwitchRow(title="Verificar atualizações do app ao abrir",
                            subtitle="Consulta a última versão publicada no GitHub")
        row.set_active(bool(self.cfg.get("check_updates", True)))
        row.connect("notify::active", lambda r, _p: self._set("check_updates", r.get_active()))
        group.add(row)

        origin = "pacote instalado" if updater.is_installed_package() else "código-fonte"
        version = Adw.ActionRow(title="Versão",
                                subtitle=f"{updater.current_version()} ({origin})")
        btn = Gtk.Button(label="Verificar agora", valign=Gtk.Align.CENTER)
        btn.connect("clicked", lambda _b: self.win.updates.check(manual=True))
        version.add_suffix(btn)
        group.add(version)

        catalog = self.cfg.catalog

        def models_subtitle():
            return (f"Atualizada {format_refreshed(catalog.fetched_at())} · "
                    "sozinha na primeira abertura do dia")

        models_row = Adw.ActionRow(title="Lista de modelos", subtitle=models_subtitle())
        models_btn = Gtk.Button(label="Atualizar agora", valign=Gtk.Align.CENTER)

        def on_models_done(_upd):
            models_btn.set_sensitive(True)
            models_row.set_subtitle(models_subtitle())

        def on_models_clicked(_b):
            if self._pending_keys:
                self.win.toast("Salve as preferências para usar as chaves novas na atualização")
            models_btn.set_sensitive(False)
            self.win.models.refresh(manual=True, on_finished=on_models_done)

        models_btn.connect("clicked", on_models_clicked)
        models_row.add_suffix(models_btn)
        group.add(models_row)
        return group
