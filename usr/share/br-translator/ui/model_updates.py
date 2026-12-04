# -*- coding: utf-8 -*-
"""
Atualização da lista de modelos na interface.

Roda sozinha na primeira abertura do app em cada dia, quando uma chave de
API nova é salva nas Preferências (só para aquele provedor) e quando o
usuário pede. A busca na rede acontece numa thread; o resultado é aplicado na
thread da interface, que também mostra os avisos:

  - o modelo recomendado mudou (quem usa o modo recomendado já passa a usá-lo);
  - o modelo escolhido à mão não existe mais, com botão para trocar.

A lógica fica em core/models.py.
"""

import threading
from datetime import datetime

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib  # noqa: E402

import core  # noqa: E402
from core import models  # noqa: E402


def format_refreshed(ts: float) -> str:
    if not ts:
        return "nunca"
    when = datetime.fromtimestamp(ts)
    if when.date() == datetime.now().date():
        return f"hoje às {when:%H:%M}"
    return f"{when:%d/%m/%Y às %H:%M}"


class ModelUpdateManager:
    def __init__(self, window):
        self.win = window
        self.cfg = window.config
        self.catalog = window.config.catalog
        self._running = False
        self._callbacks = []
        self._queued = None   # pedido que chegou durante outra atualização

    @property
    def running(self) -> bool:
        return self._running

    def auto_refresh(self):
        """Ao abrir: atualiza em segundo plano o que ainda não foi atualizado
        hoje (recomendações e/ou provedores), sem alarde."""
        recs, providers = self.catalog.pending(self.cfg)
        if recs or providers:
            self.refresh(manual=False, providers=providers, recommendations=recs)
        else:
            # Mesmo sem baixar nada, confere a configuração contra o cache
            # (ex.: o usuário trocou de modelo e ele já constava como removido).
            self._notify(models.check_models(self.cfg, self.catalog))
            self.cfg.save()

    def refresh(self, manual=True, on_finished=None, providers=None, recommendations=True):
        """Atualiza recomendações e listas (providers=None: todos).
        on_finished(update) é chamado na thread da interface quando termina."""
        if on_finished:
            self._callbacks.append(on_finished)
        if self._running:
            # Junta com um pedido já na fila; roda quando a atual terminar.
            q = self._queued or {"manual": False, "providers": [], "recommendations": False}
            q["manual"] = q["manual"] or manual
            q["recommendations"] = q["recommendations"] or recommendations
            q["providers"] = (None if providers is None or q["providers"] is None
                              else sorted(set(q["providers"]) | set(providers)))
            self._queued = q
            return
        self._running = True
        if manual:
            self.win.toast("Atualizando a lista de modelos…")

        def worker():
            try:
                upd = models.fetch_update(self.cfg, providers, recommendations)
            except Exception as exc:  # nunca deixar a interface esperando
                upd = models.CatalogUpdate(errors={"recommendations": str(exc)})
            GLib.idle_add(self._done, upd, manual)

        threading.Thread(target=worker, daemon=True).start()

    def _done(self, upd, manual):
        self._running = False
        self.catalog.apply(upd)
        changes = models.check_models(self.cfg, self.catalog)
        self.cfg.save()
        self.win.sync_from_config()
        self._notify(changes)

        if manual:
            self.win.toast(self._summary(upd), timeout=6)
        elif upd.errors:
            print(f"[{core.APP_NAME}] Atualização de modelos incompleta (tenta de novo na "
                  f"próxima abertura): {upd.errors}")

        queued, self._queued = self._queued, None
        if queued:
            self.refresh(**queued)
            return GLib.SOURCE_REMOVE  # os callbacks esperam a próxima rodada

        callbacks, self._callbacks = self._callbacks, []
        for cb in callbacks:
            try:
                cb(upd)
            except Exception as exc:  # um callback com problema não trava os outros
                print(f"[{core.APP_NAME}] {exc}")
        return GLib.SOURCE_REMOVE

    def _summary(self, upd) -> str:
        if not upd.any_success and not upd.skipped:
            return "Não foi possível atualizar a lista de modelos (sem conexão?)"
        parts = []
        for pid in self.cfg.enabled_providers():
            prov = core.PROVIDERS[pid]
            if not models.local_list_wanted(self.cfg, pid):
                continue   # IA local gerenciada: não há lista a baixar
            if prov.local and pid in upd.errors:
                parts.append(f"{prov.name}: servidor parado")
            elif pid in upd.lists:
                parts.append(f"{prov.name}: {len(upd.lists[pid])} modelos")
            elif pid in upd.skipped:
                parts.append(f"{prov.name}: sem chave")
            elif pid in upd.errors:
                parts.append(f"{prov.name}: falhou")
        return "Lista de modelos atualizada — " + ", ".join(parts)

    # -- avisos --------------------------------------------------------------
    def _notify(self, changes):
        for ch in changes:
            name = core.PROVIDERS[ch.provider].name
            if ch.kind == "default-updated":
                self.win.toast(f"{name}: o modelo recomendado agora é {ch.new}", timeout=6)
            elif ch.kind == "model-unavailable":
                self.win.toast(
                    f"{name}: o modelo {ch.old} não está mais disponível",
                    timeout=0,  # fica até o usuário decidir
                    on_click=(f"Usar {ch.new}",
                              lambda pid=ch.provider, new=ch.new: self.use_model(pid, new)))

    def use_model(self, pid, model):
        """Troca para o modelo sugerido; se for o recomendado, volta ao modo automático."""
        auto = model == self.catalog.default_model(pid)
        self.cfg.set_model(pid, model, auto=auto)
        self.cfg[f"{pid}_model_last"] = self.catalog.default_model(pid)
        self.cfg.save()
        self.win.sync_from_config()
        self.win.toast(f"{core.PROVIDERS[pid].name}: usando {model}")
