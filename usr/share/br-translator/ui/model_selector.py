# -*- coding: utf-8 -*-
"""
Seletor de modelo do cabeçalho.

Junta os modelos dos dois provedores numa lista só: escolher o modelo define
o provedor. Sem busca, mostra os recomendados de cada provedor, o modelo em
uso e os usados recentemente; com busca, procura em todos os modelos
conhecidos (catálogo atualizado diariamente, veja core/models.py).

Abaixo dos recomendados de cada provedor remoto (OpenRouter e Maritaca) há o
botão "Mostrar Todos", que expande a seção com todos os modelos do catálogo
daquele provedor; na seção expandida ele vira "Mostrar Menos". A expansão vale
enquanto o menu está aberto: ao reabrir, a lista volta a ficar compacta.

Escolher o modelo "recomendado" de um provedor liga o modo automático: o app
passa a seguir a recomendação quando ela mudar. Qualquer outro modelo fica
fixo até o usuário trocar.

A seção "IA local" aparece sempre: desativada, mostra uma linha "Ativar IA
local…" que abre as Preferências nesse grupo. Ativada, no modo gerenciado
(llama.cpp iniciado pelo app) a lista mostra os modelos sugeridos, baixados ou
não; no modo "servidor próprio", os modelos que o servidor informa.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

import core  # noqa: E402
from core import models  # noqa: E402

from .model_updates import format_refreshed  # noqa: E402

MAX_RESULTS_PER_PROVIDER = 150
MAX_RECENT = 8

# Marcador da linha "Mostrar Todos" na lista de entradas. IDs válidos de
# modelo nunca contêm \x00 (veja models._valid_id), então não há colisão.
_SHOW_ALL = "\x00show-all"


class _LocalInfo:
    """Descrição de um modelo local sugerido (no lugar de models.ModelInfo)."""

    def __init__(self, model):
        self.id, self.name, self.model = model.id, model.name, model

    def describe(self) -> str:
        from core import local_llm
        state = ("baixado" if self.model.installed
                 else f"download de {local_llm.human_size(self.model.size)}")
        return f"{self.model.requirements} · {state}"


class ModelSelector(Gtk.MenuButton):
    def __init__(self, window):
        super().__init__(tooltip_text="Modelo de IA (Ctrl+M)")
        self.win = window
        self.cfg = window.config
        self.catalog = window.config.catalog
        self._search_source = 0
        self._expanded: set[str] = set()   # provedores com "Mostrar Todos" ativo

        # Rótulo do botão: "S5  Maritaca AI ▾"
        box = Gtk.Box(spacing=6)
        self.model_label = Gtk.Label(ellipsize=Pango.EllipsizeMode.END, max_width_chars=24)
        self.model_label.add_css_class("heading")
        self.provider_label = Gtk.Label()
        self.provider_label.add_css_class("dim-label")
        self.provider_label.add_css_class("caption")
        box.append(self.model_label)
        box.append(self.provider_label)
        box.append(Gtk.Image(icon_name="pan-down-symbolic"))
        self.set_child(box)

        # Popover com busca e lista agrupada por provedor
        self.popover = Gtk.Popover()
        self.set_popover(self.popover)
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                       margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
        self.search = Gtk.SearchEntry(placeholder_text="Buscar em todos os modelos")
        self.listbox = Gtk.ListBox(activate_on_single_click=True)
        self.listbox.add_css_class("navigation-sidebar")
        self.listbox.set_header_func(self._header_func)
        scrolled = Gtk.ScrolledWindow(child=self.listbox, min_content_width=440,
                                      min_content_height=380, vexpand=True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        footer = Gtk.Box(spacing=6)
        self.status = Gtk.Label(xalign=0, hexpand=True, wrap=True, max_width_chars=48)
        self.status.add_css_class("dim-label")
        self.status.add_css_class("caption")
        self.spinner = Gtk.Spinner(visible=False)
        self.refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic",
                                      tooltip_text="Atualizar a lista de modelos")
        self.refresh_btn.add_css_class("flat")
        footer.append(self.status)
        footer.append(self.spinner)
        footer.append(self.refresh_btn)
        vbox.append(self.search)
        vbox.append(scrolled)
        vbox.append(footer)
        self.popover.set_child(vbox)

        self.search.connect("search-changed", self._on_search_changed)
        self.search.connect("activate", self._on_search_activate)
        self.listbox.connect("row-activated", self._on_row_activated)
        self.refresh_btn.connect("clicked", self._on_refresh)
        self.popover.connect("show", self._on_show)
        self.update_label()

    # -- rótulo --------------------------------------------------------------
    def update_label(self):
        pid = self.cfg["provider"]
        model = self.cfg.model(pid)
        self.model_label.set_text(model)
        self.provider_label.set_text(core.PROVIDERS[pid].name)
        auto = " (recomendado, atualiza sozinho)" if self.cfg.model_auto(pid) else ""
        if core.PROVIDERS[pid].local and hasattr(self.win, "local"):
            auto = f" · servidor {self.win.local.short_state()}"
        self.set_tooltip_text(f"{core.PROVIDERS[pid].name} · {model}{auto}\n"
                              "Clique para escolher outro modelo (Ctrl+M)")

    # -- lista ---------------------------------------------------------------
    def _on_show(self, _pop):
        self._expanded.clear()   # cada abertura começa compacta
        self.search.set_text("")
        self.rebuild()
        self.search.grab_focus()

    def _entries(self, query: str):
        """Lista de (provedor, id, info, recomendado?) a exibir."""
        query = query.strip().casefold()
        recent = [tuple(x.split(":", 1)) for x in self.cfg.get("recent_models") or []
                  if isinstance(x, str) and ":" in x]
        out = []
        current_pid = self.cfg["provider"]
        enabled = self.cfg.enabled_providers()
        order = [current_pid] + [p for p in enabled if p != current_pid]
        for pid in order:  # provedor em uso primeiro
            if pid not in enabled:
                continue
            if pid == "local" and self.cfg.local_managed():
                out.extend(self._local_entries(query))
                continue
            infos = self.catalog.models(pid)
            by_id = {i.id.casefold(): i for i in infos}
            # (IA local desativada: linha de atalho no fim, ver abaixo)
            default = self.catalog.default_model(pid)
            recommended = self.catalog.recommended(pid)
            seen = set()

            def add(mid, rec=False):
                key = mid.casefold()
                if not mid or key in seen:
                    return
                seen.add(key)
                out.append((pid, mid, by_id.get(key), rec or key == default.casefold()))

            if not query:
                add(default, True)
                current = self.cfg.model(pid)
                if pid == self.cfg["provider"] or not self.cfg.model_auto(pid):
                    add(current)
                for rpid, rmid in recent:
                    if rpid == pid:
                        add(rmid)
                for mid in recommended:
                    add(mid, True)
                if self._can_show_all(pid):
                    expanded = pid in self._expanded
                    if expanded:
                        for info in infos:
                            add(info.id)
                    # O botão só aparece se houver algo a mais para mostrar
                    # (ou, expandido, para poder recolher de novo).
                    if expanded or any(i.id.casefold() not in seen for i in infos):
                        out.append((pid, _SHOW_ALL, None, False))
            else:
                count = 0
                candidates = [*recommended, *(i.id for i in infos)]
                for mid in candidates:
                    info = by_id.get(mid.casefold())
                    text = f"{mid} {info.name if info else ''}".casefold()
                    if all(part in text for part in query.split()):
                        before = len(seen)
                        add(mid, mid in recommended)
                        count += len(seen) - before
                        if count >= MAX_RESULTS_PER_PROVIDER:
                            break
        if "local" not in enabled and (not query or "local" in query or "gemma" in query):
            out.insert(0, ("local", "", None, False))   # "Ativar IA local…", no topo
        return out

    @staticmethod
    def _can_show_all(pid) -> bool:
        """"Mostrar Todos" só nos provedores remotos (OpenRouter e Maritaca)."""
        return not core.PROVIDERS[pid].local

    def _local_entries(self, query):
        """Modelos sugeridos da IA local gerenciada (e o .gguf próprio, se houver)."""
        from core import local_llm
        current = self.cfg.model("local")
        entries = []
        if self.cfg.get("local_model_file"):
            entries.append(("local", current, None, False))
        best = local_llm.auto_choice()   # o "recomendado" é o indicado para este PC
        for model in local_llm.PRESETS:
            entries.append(("local", model.id, _LocalInfo(model), model.id == best))
        query = query.strip().casefold()
        if query:
            entries = [e for e in entries
                       if all(part in f"{e[1]} {e[2].name if e[2] else ''}".casefold()
                              for part in query.split())]
        return entries

    def rebuild(self):
        # Remove só as linhas (os cabeçalhos de seção saem junto com elas).
        row = self.listbox.get_row_at_index(0)
        while row:
            self.listbox.remove(row)
            row = self.listbox.get_row_at_index(0)

        query = self.search.get_text()
        entries = self._entries(query)
        current = (self.cfg["provider"], self.cfg.model(self.cfg["provider"]).casefold())
        for pid, mid, info, rec in entries:
            if mid == _SHOW_ALL:
                self.listbox.append(self._make_show_all_row(pid))
                continue
            self.listbox.append(self._make_row(pid, mid, info, rec,
                                               (pid, mid.casefold()) == current))

        if query and not entries:
            self.status.set_text("Nenhum modelo encontrado. Pressione Enter para usar "
                                 f"“{query.strip()}” como ID no provedor atual.")
        else:
            totals = [f"{core.PROVIDERS[p].name}: {len(self.catalog.models(p)) or '—'}"
                      for p in self.cfg.enabled_providers()
                      if not (p == "local" and self.cfg.local_managed())]
            self.status.set_text(" · ".join(totals) + " modelos · atualizada "
                                 + format_refreshed(self.catalog.fetched_at()))

    def _make_row(self, pid, mid, info, recommended, selected):
        row = Gtk.ListBoxRow()
        row.pid, row.model_id = pid, mid
        if pid == "local" and not mid:
            return self._make_enable_local_row(row)
        hbox = Gtk.Box(spacing=8, margin_top=3, margin_bottom=3)
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
        title_box = Gtk.Box(spacing=6)
        # Modelos locais sugeridos: o nome legível (o ID fica na dica).
        local_name = info.name if isinstance(info, _LocalInfo) else ""
        title = Gtk.Label(label=local_name or mid, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        if local_name:
            title.set_tooltip_text(f"{mid}\n{info.model.summary}")
        title_box.append(title)
        if recommended and (isinstance(info, _LocalInfo)
                            or mid.casefold() == self.catalog.default_model(pid).casefold()):
            tag = Gtk.Label(label="recomendado")
            tag.add_css_class("br-tag")
            title_box.append(tag)
        vbox.append(title_box)
        desc = info.describe() if info else ""
        if desc:
            sub = Gtk.Label(label=desc, xalign=0, ellipsize=Pango.EllipsizeMode.END)
            sub.add_css_class("dim-label")
            sub.add_css_class("caption")
            vbox.append(sub)
        hbox.append(vbox)
        check = Gtk.Image(icon_name="object-select-symbolic", opacity=1 if selected else 0)
        hbox.append(check)
        row.set_child(hbox)
        return row

    def _make_show_all_row(self, pid):
        """Botão "Mostrar Todos" / "Mostrar Menos" no fim da seção do provedor."""
        row = Gtk.ListBoxRow(selectable=False)
        row.pid, row.model_id, row.show_all = pid, "", True
        row.add_css_class("br-show-all")
        name = core.PROVIDERS[pid].name
        content = Gtk.Box(spacing=6)
        if pid in self._expanded:
            content.append(Gtk.Image(icon_name="pan-up-symbolic"))
            content.append(Gtk.Label(label="Mostrar Menos"))
            tip = f"Voltar a mostrar só os recomendados do {name}"
        else:
            total = len(self.catalog.models(pid))
            content.append(Gtk.Image(icon_name="pan-down-symbolic"))
            content.append(Gtk.Label(label="Mostrar Todos"))
            count = Gtk.Label(label=f"{total} modelos")
            count.add_css_class("dim-label")
            count.add_css_class("caption")
            content.append(count)
            tip = f"Ver todos os {total} modelos do {name}"
        # O botão não recebe foco próprio: pelo teclado, Enter na linha faz o
        # mesmo (veja _on_row_activated), como nas demais linhas da lista.
        button = Gtk.Button(child=content, focusable=False, halign=Gtk.Align.START,
                            margin_top=2, margin_bottom=2, tooltip_text=tip)
        button.add_css_class("flat")
        button.connect("clicked", lambda _b: self._request_toggle(row))
        row.set_child(button)
        return row

    @staticmethod
    def _make_enable_local_row(row):
        hbox = Gtk.Box(spacing=8, margin_top=3, margin_bottom=3)
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True)
        title = Gtk.Label(label="Ativar IA local…", xalign=0)
        sub = Gtk.Label(label="Gemma 4 no seu computador, sem internet · veja se o PC dá conta",
                        xalign=0, ellipsize=Pango.EllipsizeMode.END)
        sub.add_css_class("dim-label")
        sub.add_css_class("caption")
        vbox.append(title)
        vbox.append(sub)
        hbox.append(vbox)
        hbox.append(Gtk.Image(icon_name="go-next-symbolic"))
        row.set_child(hbox)
        return row

    def _header_func(self, row, before):
        if before is not None and before.pid == row.pid:
            row.set_header(None)
            return
        prov = core.PROVIDERS[row.pid]
        text = prov.name
        if prov.local and not self.cfg.get("local_enabled"):
            text += " — desativada"
        elif prov.local:
            text += f" — {self.win.local.short_state()}"
        elif prov.models_need_key and not self.cfg.api_key(row.pid):
            text += " — sem chave de API"
        label = Gtk.Label(label=text, xalign=0, margin_start=6,
                          margin_top=6 if before is None else 12, margin_bottom=2)
        label.add_css_class("heading")
        label.add_css_class("dim-label")
        row.set_header(label)

    # -- eventos -------------------------------------------------------------
    def _on_search_changed(self, _entry):
        if self._search_source:
            GLib.source_remove(self._search_source)
        self._search_source = GLib.timeout_add(150, self._run_search)

    def _run_search(self):
        self._search_source = 0
        self.rebuild()
        return GLib.SOURCE_REMOVE

    def _on_search_activate(self, entry):
        row = self.listbox.get_row_at_index(0)
        if row:
            self._on_row_activated(self.listbox, row)
            return
        text = entry.get_text().strip()
        if text and models._valid_id(text):
            self.popover.popdown()
            self.win.select_model(self.cfg["provider"], text)

    def _on_row_activated(self, _lb, row):
        if getattr(row, "show_all", False):
            self._request_toggle(row)   # expande/recolhe sem fechar o menu
            return
        self.popover.popdown()
        if row.pid == "local" and not row.model_id:
            self.win.show_preferences(focus="local")
            return
        self.win.select_model(row.pid, row.model_id)

    def _request_toggle(self, row):
        # A lista é refeita fora do sinal: a linha (e o botão) que disparou o
        # clique é destruída na reconstrução.
        GLib.idle_add(self._toggle_show_all, row.pid, row.get_index())

    def _toggle_show_all(self, pid, index):
        if pid in self._expanded:
            self._expanded.discard(pid)
        else:
            self._expanded.add(pid)
        expanding = pid in self._expanded
        self.rebuild()

        def focus():
            # Expandindo: a linha que estava no lugar do botão agora é o
            # primeiro modelo novo. Recolhendo: volta ao botão do provedor.
            # O foco faz a lista rolar até ela.
            target = self.listbox.get_row_at_index(index) if expanding else None
            if target is None or target.pid != pid:
                target = self._show_all_row(pid)
            if target is not None:
                target.grab_focus()
            return GLib.SOURCE_REMOVE

        GLib.idle_add(focus)   # depois do layout, para a rolagem acertar
        return GLib.SOURCE_REMOVE

    def _show_all_row(self, pid):
        i = 0
        row = self.listbox.get_row_at_index(0)
        while row:
            if getattr(row, "show_all", False) and row.pid == pid:
                return row
            i += 1
            row = self.listbox.get_row_at_index(i)
        return None

    def _on_refresh(self, _btn):
        self.spinner.set_visible(True)
        self.spinner.start()
        self.refresh_btn.set_sensitive(False)

        def done(_upd):
            self.spinner.stop()
            self.spinner.set_visible(False)
            self.refresh_btn.set_sensitive(True)
            if self.popover.get_visible():
                self.rebuild()

        self.win.models.refresh(manual=True, on_finished=done)


def remember_recent(cfg, pid, model):
    """Guarda o modelo entre os usados recentemente (para aparecer na lista)."""
    key = f"{pid}:{model}"
    recent = [x for x in (cfg.get("recent_models") or []) if x != key]
    cfg["recent_models"] = [key, *recent][:MAX_RECENT]
