# -*- coding: utf-8 -*-
"""
Diálogo de Preferências.

As alterações ficam num rascunho e só valem ao clicar em **Salvar** (o botão
só acende quando algo mudou). Fechar com alterações pendentes pergunta se o
usuário quer salvar ou descartar. Ações imediatas (apagar histórico,
verificar atualizações, atualizar a lista de modelos) continuam imediatas.

Tom, temperatura e modelo ficam na janela principal, porque mudam conforme o
texto e o modelo usados.
"""

import os

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

import core  # noqa: E402
from core import secret_store, updater  # noqa: E402

from .model_updates import format_refreshed  # noqa: E402
from .utils import (  # noqa: E402
    OPACITY_MAX,
    OPACITY_MIN,
    apply_window_opacity,
    new_alert,
    normalize_opacity,
    open_uri,
    present_alert,
)

_HAS_DIALOG = hasattr(Adw, "Dialog")  # libadwaita >= 1.5
_Base = Adw.Dialog if _HAS_DIALOG else Adw.Window


class PreferencesDialog(_Base):
    def __init__(self, window: Adw.ApplicationWindow):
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
        page.add(self._appearance_group())
        for pid in core.PROVIDER_IDS:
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

        if _HAS_DIALOG:
            self.set_child(view)
            self.connect("close-attempt", lambda *_: self._confirm_discard())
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
        self.cfg.update(self._draft)
        self.cfg.save()
        self._draft.clear()
        self._pending_keys.clear()
        self._update_dirty()
        self.win.sync_from_config()

        # Chave nova: baixa já a lista de modelos daquele provedor.
        refresh = [pid for pid in changed_keys if self.cfg.api_key(pid)]
        if refresh:
            self.win.models.refresh(manual=False, providers=refresh, recommendations=False)

        self.win.toast("Preferências salvas")
        self._force_close()

    def _force_close(self):
        self._closing = True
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
                        "(Wayland, KWin, Mutter e outros).")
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
        return group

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
