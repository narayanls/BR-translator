# -*- coding: utf-8 -*-
"""Diálogo de Preferências: tradução, provedores (chaves e modelos) e histórico."""

import os

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk, Pango  # noqa: E402

import core  # noqa: E402
from core import secret_store, updater  # noqa: E402

from .model_updates import format_refreshed  # noqa: E402
from .utils import open_uri  # noqa: E402

_PrefsBase = getattr(Adw, "PreferencesDialog", None) or Adw.PreferencesWindow


class PreferencesDialog(_PrefsBase):
    def __init__(self, window: Adw.ApplicationWindow):
        super().__init__()
        self.win = window
        self.cfg = window.config
        self._pending_keys = {}   # chaves editadas, gravadas no secrets.json ao fechar
        self.set_title("Preferências")
        if _PrefsBase is Adw.PreferencesWindow:
            self.set_transient_for(window)
            self.set_modal(True)
            self.connect("close-request", self._on_closed)
        else:
            self.connect("closed", self._on_closed)

        page = Adw.PreferencesPage(title="Geral", icon_name="preferences-system-symbolic")
        page.add(self._translation_group())
        for pid in core.PROVIDER_IDS:
            page.add(self._provider_group(pid))
        page.add(self._history_group())
        page.add(self._updates_group())
        self.add(page)

    def present_for(self, parent):
        if _PrefsBase is Adw.PreferencesWindow:
            self.present()
        else:
            self.present(parent)

    # -- grupos ------------------------------------------------------------
    def _combo(self, title, labels, selected, on_change, subtitle=None) -> Adw.ComboRow:
        row = Adw.ComboRow(title=title, model=Gtk.StringList.new(labels))
        if subtitle:
            row.set_subtitle(subtitle)
        row.set_selected(max(0, selected))
        row.connect("notify::selected", lambda r, _p: on_change(r.get_selected()))
        return row

    def _translation_group(self):
        cfg = self.cfg
        group = Adw.PreferencesGroup(title="Tradução")

        names = [core.PROVIDERS[p].name for p in core.PROVIDER_IDS]
        group.add(self._combo(
            "Provedor de IA", names, core.PROVIDER_IDS.index(cfg["provider"]),
            lambda i: cfg.__setitem__("provider", core.PROVIDER_IDS[i])))

        pt_codes = ["pt-BR", "pt-PT"]
        group.add(self._combo(
            "Português preferido", [core.lang_name(c) for c in pt_codes],
            pt_codes.index(cfg["pt_variant"]) if cfg["pt_variant"] in pt_codes else 0,
            lambda i: cfg.__setitem__("pt_variant", pt_codes[i]),
            subtitle="Usado com “Detectar idioma” quando o texto já está no idioma de destino"))

        other = [c for c, _n, _p in core.LANGUAGES if not core.is_portuguese(c)]
        sec = cfg["secondary_lang"] if cfg["secondary_lang"] in other else "en"
        row = self._combo(
            "Texto já em português vira", [core.lang_name(c) for c in other], other.index(sec),
            lambda i: cfg.__setitem__("secondary_lang", other[i]),
            subtitle="Com “Detectar idioma” e destino em português")
        if hasattr(row, "set_enable_search"):  # libadwaita >= 1.4
            row.set_expression(Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
            row.set_enable_search(True)
        group.add(row)

        group.add(self._combo(
            "Tom", [t[1] for t in core.TONES], core.TONE_IDS.index(cfg["tone"]),
            lambda i: cfg.__setitem__("tone", core.TONE_IDS[i])))

        temp = Adw.SpinRow.new_with_range(0.0, 1.5, 0.1)
        temp.set_title("Temperatura")
        temp.set_subtitle("Valores baixos deixam a tradução mais fiel e previsível")
        temp.set_digits(1)
        temp.set_value(float(cfg.get("temperature", 0.2)))
        temp.connect("notify::value",
                     lambda r, _p: cfg.__setitem__("temperature", round(r.get_value(), 2)))
        group.add(temp)

        auto = Adw.SwitchRow(title="Traduzir automaticamente ao digitar",
                             subtitle="Faz uma requisição após uma pausa na digitação")
        auto.set_active(bool(cfg.get("auto_translate")))
        auto.connect("notify::active", lambda r, _p: cfg.__setitem__("auto_translate", r.get_active()))
        group.add(auto)

        stream = Adw.SwitchRow(title="Mostrar a tradução enquanto é gerada")
        stream.set_active(bool(cfg.get("stream", True)))
        stream.connect("notify::active", lambda r, _p: cfg.__setitem__("stream", r.get_active()))
        group.add(stream)

        extra = Adw.EntryRow(title="Instruções extras (ex.: manter termos técnicos em inglês)")
        extra.set_text(cfg.get("custom_instructions", ""))
        extra.connect("changed", lambda r: cfg.__setitem__("custom_instructions", r.get_text()))
        group.add(extra)
        return group

    def _provider_group(self, pid):
        cfg = self.cfg
        prov = core.PROVIDERS[pid]
        group = Adw.PreferencesGroup(title=prov.name)
        desc = "A chave fica em secrets.json, separada das outras configurações."
        if os.environ.get(prov.key_env):
            desc += (f" A variável {prov.key_env} está definida e será usada "
                     "se o campo da chave ficar vazio.")
        group.set_description(desc)

        key_row = Adw.PasswordEntryRow(title="Chave de API")
        key_row.set_text(cfg.stored_api_key(pid))
        key_row.connect("changed",
                        lambda r: self._pending_keys.__setitem__(pid, r.get_text().strip()))
        group.add(key_row)

        catalog = cfg.catalog
        recommended_now = catalog.default_model(pid)
        auto_row = Adw.SwitchRow(title="Usar o modelo recomendado",
                                 subtitle=f"Atualizado automaticamente · agora: {recommended_now}")
        auto_row.set_active(cfg.model_auto(pid))
        group.add(auto_row)

        model_row = Adw.EntryRow(title="Modelo")
        state = {"guard": False}

        def refresh_warning():
            text = model_row.get_text().strip()
            if catalog.is_available(pid, text) is False:
                model_row.set_title("Modelo — não está mais disponível no provedor")
                model_row.add_css_class("warning")
            else:
                model_row.set_title("Modelo" if not auto_row.get_active()
                                    else "Modelo (recomendado)")
                model_row.remove_css_class("warning")

        def set_text(text):
            state["guard"] = True
            model_row.set_text(text)
            state["guard"] = False
            refresh_warning()

        def on_model_changed(row):
            if state["guard"] or auto_row.get_active():
                return
            cfg.set_model(pid, row.get_text(), auto=False)
            refresh_warning()

        def on_auto_toggled(row, _pspec):
            auto = row.get_active()
            if auto:
                cfg.set_model(pid, None, auto=True)
                cfg[f"{pid}_model_last"] = catalog.default_model(pid)
                set_text(catalog.default_model(pid))
            else:
                cfg.set_model(pid, model_row.get_text(), auto=False)
            model_row.set_editable(not auto)
            refresh_warning()

        model_row.connect("changed", on_model_changed)
        auto_row.connect("notify::active", on_auto_toggled)
        model_row.add_suffix(self._model_picker(pid, auto_row, set_text, key_row))
        set_text(cfg.model(pid))
        model_row.set_editable(not cfg.model_auto(pid))
        refresh_warning()
        group.add(model_row)

        link = Adw.ActionRow(title="Obter chave de API", subtitle=prov.keys_url, activatable=True)
        link.add_suffix(Gtk.Image(icon_name="adw-external-link-symbolic"))
        link.connect("activated", lambda _r: open_uri(self.win, prov.keys_url))
        group.add(link)
        return group

    def _flush_keys(self):
        """Grava já as chaves digitadas (a atualização de modelos precisa delas)."""
        for pid, value in list(self._pending_keys.items()):
            if self.cfg.set_api_key(pid, value):
                del self._pending_keys[pid]

    def _model_picker(self, pid, auto_row, set_text, key_row) -> Gtk.MenuButton:
        prov = core.PROVIDERS[pid]
        catalog = self.cfg.catalog
        btn = Gtk.MenuButton(icon_name="view-list-symbolic", valign=Gtk.Align.CENTER,
                             tooltip_text="Escolher modelo da lista")
        btn.add_css_class("flat")
        pop = Gtk.Popover()
        btn.set_popover(pop)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        top = Gtk.Box(spacing=6)
        search = Gtk.SearchEntry(placeholder_text="Filtrar por nome ou ID", hexpand=True)
        refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic",
                                 tooltip_text="Atualizar a lista de modelos")
        spinner = Gtk.Spinner(visible=False)
        top.append(search)
        top.append(spinner)
        top.append(refresh_btn)
        listbox = Gtk.ListBox(activate_on_single_click=True)
        listbox.add_css_class("navigation-sidebar")
        scrolled = Gtk.ScrolledWindow(min_content_height=340, min_content_width=420,
                                      vexpand=True, child=listbox)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        status = Gtk.Label(xalign=0, wrap=True, max_width_chars=50)
        status.add_css_class("dim-label")
        status.add_css_class("caption")
        box.append(top)
        box.append(scrolled)
        box.append(status)
        pop.set_child(box)

        state = {"filter": ""}
        listbox.set_filter_func(lambda row: state["filter"] in row.search_text)

        def make_row(model_id, info, recommended):
            row = Gtk.ListBoxRow()
            row.model_id = model_id
            row.search_text = f"{model_id} {info.name if info else ''}".casefold()
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1,
                           margin_top=2, margin_bottom=2)
            title = Gtk.Label(label=model_id + ("  ★ recomendado" if recommended else ""),
                              xalign=0, ellipsize=Pango.EllipsizeMode.END)
            vbox.append(title)
            desc = info.describe() if info else ""
            if desc:
                sub = Gtk.Label(label=desc, xalign=0, ellipsize=Pango.EllipsizeMode.END)
                sub.add_css_class("dim-label")
                sub.add_css_class("caption")
                vbox.append(sub)
            row.set_child(vbox)
            return row

        def fill():
            child = listbox.get_first_child()
            while child:
                nxt = child.get_next_sibling()
                listbox.remove(child)
                child = nxt
            infos = catalog.models(pid)
            by_id = {i.id.casefold(): i for i in infos}
            rec = catalog.recommended(pid)
            rec_keys = {m.casefold() for m in rec}
            for mid in rec:  # recomendados primeiro
                listbox.append(make_row(mid, by_id.get(mid.casefold()), True))
            for info in infos:
                if info.id.casefold() not in rec_keys:
                    listbox.append(make_row(info.id, info, False))
            if infos:
                status.set_text(f"{len(infos)} modelos · lista atualizada "
                                f"{format_refreshed(catalog.fetched_at(pid))}")
            elif prov.models_need_key and not self.cfg.api_key(pid):
                status.set_text("Informe a chave de API para ver todos os modelos do "
                                f"{prov.name}. Mostrando os recomendados.")
            else:
                status.set_text("Lista completa ainda não baixada. Mostrando os recomendados.")

        def set_busy(busy):
            spinner.set_visible(busy)
            spinner.start() if busy else spinner.stop()
            refresh_btn.set_sensitive(not busy)

        def on_refreshed(upd):
            set_busy(False)
            fill()
            if pid in upd.errors:
                status.set_text(f"Falha ao atualizar: {upd.errors[pid]}")

        def do_refresh(*_):
            self._flush_keys()
            set_busy(True)
            self.win.models.refresh(manual=False, on_finished=on_refreshed)

        def on_show(_pop):
            search.grab_focus()
            fill()
            if not catalog.models(pid) and (self.cfg.api_key(pid) or not prov.models_need_key):
                do_refresh()

        def on_search(entry):
            state["filter"] = entry.get_text().strip().casefold()
            listbox.invalidate_filter()

        def on_activated(_lb, row):
            auto_row.set_active(False)
            set_text(row.model_id)
            self.cfg.set_model(pid, row.model_id, auto=False)
            pop.popdown()

        search.connect("search-changed", on_search)
        refresh_btn.connect("clicked", do_refresh)
        pop.connect("show", on_show)
        listbox.connect("row-activated", on_activated)
        return btn

    def _history_group(self):
        cfg = self.cfg
        group = Adw.PreferencesGroup(title="Histórico")
        row = Adw.SwitchRow(title="Salvar histórico de traduções",
                            subtitle="Guardado apenas neste computador")
        row.set_active(bool(cfg.get("history_enabled", True)))
        row.connect("notify::active", lambda r, _p: cfg.__setitem__("history_enabled", r.get_active()))
        group.add(row)

        clear = Adw.ActionRow(title="Apagar histórico")
        btn = Gtk.Button(label="Apagar", valign=Gtk.Align.CENTER)
        btn.add_css_class("destructive-action")
        btn.connect("clicked", lambda _b: self.win.clear_history())
        clear.add_suffix(btn)
        group.add(clear)
        return group

    def _updates_group(self):
        cfg = self.cfg
        group = Adw.PreferencesGroup(title="Atualizações")

        row = Adw.SwitchRow(title="Verificar atualizações ao abrir",
                            subtitle="Consulta a última versão publicada no GitHub")
        row.set_active(bool(cfg.get("check_updates", True)))
        row.connect("notify::active", lambda r, _p: cfg.__setitem__("check_updates", r.get_active()))
        group.add(row)

        origin = "pacote instalado" if updater.is_installed_package() else "código-fonte"
        version = Adw.ActionRow(title="Versão",
                                subtitle=f"{updater.current_version()} ({origin})")
        btn = Gtk.Button(label="Verificar agora", valign=Gtk.Align.CENTER)
        btn.connect("clicked", lambda _b: self.win.updates.check(manual=True))
        version.add_suffix(btn)
        group.add(version)

        catalog = cfg.catalog
        models_row = Adw.ActionRow(
            title="Lista de modelos",
            subtitle=f"Atualizada {format_refreshed(catalog.fetched_at())} · "
                     "sozinha na primeira abertura do dia")
        models_btn = Gtk.Button(label="Atualizar agora", valign=Gtk.Align.CENTER)

        def on_models_done(_upd):
            models_btn.set_sensitive(True)
            models_row.set_subtitle(f"Atualizada {format_refreshed(catalog.fetched_at())} · "
                                    "sozinha na primeira abertura do dia")

        def on_models_clicked(_b):
            self._flush_keys()
            models_btn.set_sensitive(False)
            self.win.models.refresh(manual=True, on_finished=on_models_done)

        models_btn.connect("clicked", on_models_clicked)
        models_row.add_suffix(models_btn)
        group.add(models_row)
        return group

    def _on_closed(self, *_):
        failed = [core.PROVIDERS[pid].name for pid, value in self._pending_keys.items()
                  if not self.cfg.set_api_key(pid, value)]
        self._pending_keys.clear()
        if failed:
            self.win.toast("Não foi possível salvar a chave de API ("
                           + ", ".join(failed) + ") em "
                           + secret_store.secrets_path(self.cfg.config_dir))
        self.cfg.save()
        self.win.sync_from_config()
        return False
