# -*- coding: utf-8 -*-
"""
Catálogo de modelos do BR-translator.

Os modelos dos provedores mudam com o tempo (novos lançamentos, versões
desativadas). Este módulo junta três fontes:

  1. models.json embutido no app (ao lado de main.py) — recomendações da
     versão instalada, usadas offline;
  2. o mesmo models.json baixado do GitHub (branch main) — permite trocar o
     modelo padrão ou indicar substitutos sem lançar uma versão nova do app;
  3. a lista ao vivo do endpoint /models de cada provedor — para mostrar
     nomes/preços no seletor e detectar modelos que deixaram de existir.

A IA local (provedor "local") entra só quando está ativada e no modo
"servidor próprio" (Ollama, LM Studio...): no modo gerenciado o app já sabe
qual modelo o llama-server carregou (core/local_llm.py).

A atualização roda automaticamente na primeira abertura do app em cada dia
e fica em cache em ~/.cache/br-translator/models.json. O controle do dia é
feito por fonte (recomendações e cada provedor): um provedor que foi pulado
por falta de chave, ou que falhou, é consultado de novo assim que possível
(veja ModelCatalog.pending).

Licença: GPL-3.0-or-later
"""

from __future__ import annotations

import datetime
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from .translator import (
    APP_NAME,
    PROVIDERS,
    REPO_URL,
    VERSION,
    ApiError,
    _atomic_write_json,
    _request,
    _xdg,
)

CACHE_DIR = _xdg("XDG_CACHE_HOME", ".cache") / "br-translator"
CACHE_FILE = CACHE_DIR / "models.json"
BUNDLED_FILE = Path(__file__).resolve().parent.parent / "models.json"

_GITHUB_REPO = REPO_URL.rstrip("/").split("github.com/", 1)[-1]
MODELS_URL = os.environ.get(
    "BR_TRANSLATOR_MODELS_URL",
    f"https://raw.githubusercontent.com/{_GITHUB_REPO}/main/usr/share/br-translator/models.json",
)

# Modelos que só aceitam uma temperatura (usado se o models.json não disser nada).
BUILTIN_FIXED_TEMPERATURE = {
    "maritaca": {"S5": 1.0, "S5-nano": 1.0},
}

# IDs aceitos vindos de fora (evita lixo ou valores absurdos no models.json remoto).
_ID_RE = re.compile(r"^[\w.~:/@+\-]{1,200}$")


def _valid_id(value) -> bool:
    return isinstance(value, str) and bool(_ID_RE.match(value))


def today() -> str:
    return datetime.date.today().isoformat()


# ---------------------------------------------------------------------------
# Estruturas
# ---------------------------------------------------------------------------
@dataclass
class ModelInfo:
    id: str
    name: str = ""
    context: int = 0
    price_in: Optional[float] = None    # US$ por 1M tokens de entrada
    price_out: Optional[float] = None   # US$ por 1M tokens de saída

    def describe(self) -> str:
        """Ex.: 'Gemini 3.8 Flash · 1M de contexto · US$ 0,75 / 3,75 por 1M tokens'."""
        parts = []
        if self.name and self.name != self.id:
            parts.append(self.name)
        if self.context:
            parts.append(f"{_human_tokens(self.context)} de contexto")
        if self.price_in is not None and self.price_out is not None:
            if self.price_in == 0 and self.price_out == 0:
                parts.append("grátis")
            else:
                parts.append(f"US$ {_money(self.price_in)} / {_money(self.price_out)} por 1M tokens")
        return " · ".join(parts)


@dataclass
class CatalogUpdate:
    """Resultado de uma busca na rede (feita fora da thread da interface)."""
    recommendations: Optional[dict] = None
    recommendations_checked: bool = False   # consultou o GitHub (com ou sem arquivo)
    recommendations_missing: bool = False   # models.json ainda não publicado (HTTP 404)
    lists: Dict[str, List[ModelInfo]] = field(default_factory=dict)
    errors: Dict[str, str] = field(default_factory=dict)
    skipped: List[str] = field(default_factory=list)   # provedores sem chave

    @property
    def any_success(self) -> bool:
        return (self.recommendations is not None or self.recommendations_missing
                or bool(self.lists))


@dataclass
class ModelChange:
    provider: str
    kind: str          # "default-updated" | "model-unavailable"
    old: str
    new: str


def _human_tokens(n: int) -> str:
    if n >= 1_000_000:
        v = round(n / 1_000_000, 1)
        return f"{int(v)}M" if v.is_integer() else f"{v}M".replace(".", ",")
    if n >= 1000:
        return f"{n // 1000}K"
    return str(n)


def _money(v: float) -> str:
    s = f"{v:.2f}" if v >= 0.1 or v == 0 else f"{v:.3f}"
    return s.replace(".", ",")


# ---------------------------------------------------------------------------
# Recomendações (models.json)
# ---------------------------------------------------------------------------
def _clean_recommendations(data) -> dict:
    """Valida o models.json e devolve só o que é utilizável, por provedor."""
    out: dict = {}
    providers = data.get("providers") if isinstance(data, dict) else None
    if not isinstance(providers, dict):
        return out
    for pid, rec in providers.items():
        if pid not in PROVIDERS or not isinstance(rec, dict):
            continue
        clean: dict = {}
        if _valid_id(rec.get("default")):
            clean["default"] = rec["default"]
        recommended = rec.get("recommended")
        if isinstance(recommended, list):
            clean["recommended"] = [m for m in recommended if _valid_id(m)][:50]
        repl = rec.get("replacements")
        if isinstance(repl, dict):
            clean["replacements"] = {k: v for k, v in repl.items()
                                     if _valid_id(k) and _valid_id(v)}
        fixed = rec.get("fixed_temperature")
        if isinstance(fixed, dict):
            clean["fixed_temperature"] = {
                k: float(v) for k, v in fixed.items()
                if _valid_id(k) and isinstance(v, (int, float)) and 0 <= float(v) <= 2
            }
        if any(k in clean for k in ("default", "recommended", "replacements",
                                    "fixed_temperature")):
            out[pid] = clean
    return out


def _load_json(path: Path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Catálogo
# ---------------------------------------------------------------------------
class ModelCatalog:
    def __init__(self, cache_path: Optional[Path] = None, bundled_path: Optional[Path] = None):
        self.cache_path = Path(cache_path) if cache_path else CACHE_FILE
        self._lock = threading.RLock()
        self._bundled = _clean_recommendations(_load_json(bundled_path or BUNDLED_FILE) or {})
        cache = _load_json(self.cache_path)
        self._cache: dict = cache if isinstance(cache, dict) else {}

    # -- recomendações -------------------------------------------------------
    def _recs(self, pid: str) -> dict:
        """Recomendação efetiva: remota (GitHub) > embutida > padrão do código."""
        remote = (self._cache.get("recommendations") or {}).get(pid) or {}
        bundled = self._bundled.get(pid) or {}
        builtin = PROVIDERS[pid]
        return {
            "default": remote.get("default") or bundled.get("default") or builtin.default_model,
            "recommended": remote.get("recommended") or bundled.get("recommended")
            or list(builtin.suggested_models),
            "replacements": {**bundled.get("replacements", {}), **remote.get("replacements", {})},
            # A lista remota substitui a embutida por inteiro (assim dá para
            # remover uma restrição pelo GitHub, se o provedor mudar a regra).
            "fixed_temperature": (remote["fixed_temperature"] if "fixed_temperature" in remote
                                  else bundled["fixed_temperature"] if "fixed_temperature" in bundled
                                  else BUILTIN_FIXED_TEMPERATURE.get(pid, {})),
        }

    def fixed_temperature(self, pid: str, model: str) -> Optional[float]:
        """Temperatura obrigatória do modelo (ex.: S5 só aceita 1), ou None."""
        key = (model or "").casefold()
        for mid, value in self._recs(pid)["fixed_temperature"].items():
            if mid.casefold() == key:
                return value
        return None

    def recommended(self, pid: str) -> List[str]:
        rec = self._recs(pid)
        ids = [rec["default"]] + [m for m in rec["recommended"] if m != rec["default"]]
        return [m for m in ids if self.is_available(pid, m) is not False]

    def default_model(self, pid: str) -> str:
        """Modelo recomendado que existe no provedor (pela última lista conhecida)."""
        rec = self._recs(pid)
        candidates = [rec["default"], *rec["recommended"], PROVIDERS[pid].default_model]
        for cand in candidates:
            if cand and self.is_available(pid, cand) is not False:
                return cand
        if PROVIDERS[pid].local:
            # Servidor local sem nenhum dos recomendados: usa o que ele tem,
            # preferindo um Gemma.
            ids = [m.id for m in self.models(pid)]
            gemma = [m for m in ids if "gemma" in m.casefold()]
            if gemma or ids:
                return (gemma or ids)[0]
        return rec["default"]

    def replacement_for(self, pid: str, model: str) -> str:
        repl = {k.casefold(): v for k, v in self._recs(pid)["replacements"].items()}
        cand = repl.get((model or "").casefold())
        if cand and self.is_available(pid, cand) is not False:
            return cand
        return self.default_model(pid)

    # -- listas dos provedores -------------------------------------------------
    def models(self, pid: str) -> List[ModelInfo]:
        entry = (self._cache.get("lists") or {}).get(pid) or {}
        out = []
        for item in entry.get("models") or []:
            if isinstance(item, dict) and _valid_id(item.get("id")):
                out.append(ModelInfo(**{k: item.get(k) for k in ModelInfo.__dataclass_fields__
                                        if k in item}))
        return out

    def model_info(self, pid: str, model: str) -> Optional[ModelInfo]:
        key = (model or "").casefold()
        for info in self.models(pid):
            if info.id.casefold() == key:
                return info
        return None

    def fetched_at(self, pid: Optional[str] = None) -> float:
        if pid is None:
            return float(self._cache.get("refreshed_at") or 0)
        return float(((self._cache.get("lists") or {}).get(pid) or {}).get("fetched") or 0)

    def is_available(self, pid: str, model: str) -> Optional[bool]:
        """True/False pela última lista do provedor; None se não dá para saber
        (lista ainda não baixada, ou apelidos como ~google/… e openrouter/auto)."""
        if not model:
            return None
        if pid == "openrouter" and (model.startswith("~") or model.startswith("openrouter/")):
            return None
        ids = {m.id.casefold() for m in self.models(pid)}
        if PROVIDERS[pid].local:
            # Servidor local: a lista pode ter um modelo só (llama-server).
            return (model.casefold() in ids) if ids else None
        if len(ids) < 2:
            return None
        return model.casefold() in ids

    # -- atualização ---------------------------------------------------------
    def pending(self, config, day: Optional[str] = None):
        """O que ainda precisa ser atualizado hoje: (recomendações?, [provedores]).

        Um provedor entra quando a lista dele não é de hoje E dá para
        consultá-lo (tem chave, ou não precisa). Assim, ao informar uma chave
        depois da primeira abertura do dia, a lista daquele provedor é baixada
        na próxima abertura (ou na hora, pelas Preferências)."""
        day = day or today()
        recs = self._cache.get("recommendations_day") != day
        providers = []
        for pid, prov in PROVIDERS.items():
            if not local_list_wanted(config, pid):
                continue
            entry = (self._cache.get("lists") or {}).get(pid) or {}
            if entry.get("day") == day:
                continue
            if prov.models_need_key and not config.api_key(pid):
                continue
            providers.append(pid)
        return recs, providers

    def needs_daily_refresh(self, config, day: Optional[str] = None) -> bool:
        recs, providers = self.pending(config, day)
        return recs or bool(providers)

    def apply(self, update: CatalogUpdate, day: Optional[str] = None) -> None:
        day = day or today()
        with self._lock:
            if update.recommendations is not None:
                self._cache["recommendations"] = update.recommendations
            if update.recommendations is not None or update.recommendations_missing:
                self._cache["recommendations_day"] = day
            lists = self._cache.setdefault("lists", {})
            now = time.time()
            for pid, infos in update.lists.items():
                lists[pid] = {"fetched": now, "day": day, "models": [asdict(m) for m in infos]}
            if update.any_success:
                self._cache["refreshed_at"] = now
            self.save()

    def save(self) -> None:
        try:
            _atomic_write_json(self.cache_path, self._cache)
        except OSError as exc:
            print(f"[{APP_NAME}] Erro ao salvar o cache de modelos: {exc}")


# ---------------------------------------------------------------------------
# Rede
# ---------------------------------------------------------------------------
def local_list_wanted(config, pid: str) -> bool:
    """A lista de modelos deste provedor deve ser consultada?

    Provedores na nuvem: sempre. IA local: só ativada e no modo "servidor
    próprio" (no gerenciado, o modelo é o do preset)."""
    if not PROVIDERS[pid].local:
        return True
    return bool(config.get("local_enabled")) and not config.local_managed()


def _per_million(value) -> Optional[float]:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return round(v * 1_000_000, 6) if v >= 0 else None


def _parse_models(pid: str, data) -> List[ModelInfo]:
    items = data.get("data", data) if isinstance(data, dict) else data
    out: Dict[str, ModelInfo] = {}
    for it in items or []:
        if isinstance(it, str):
            it = {"id": it}
        if not isinstance(it, dict) or not _valid_id(it.get("id")):
            continue
        pricing = it.get("pricing") if isinstance(it.get("pricing"), dict) else {}
        ctx = (it.get("context_length") or it.get("context_window")
               or it.get("max_context_length") or 0)
        info = ModelInfo(
            id=it["id"],
            name=str(it.get("name") or it.get("display_name") or "")[:120],
            context=int(ctx) if str(ctx).isdigit() else 0,
            price_in=_per_million(pricing.get("prompt")),
            price_out=_per_million(pricing.get("completion")),
        )
        out[info.id] = info
    return sorted(out.values(), key=lambda m: m.id.casefold())


class RecommendationsMissing(ApiError):
    """O models.json ainda não existe no GitHub: usa-se a cópia embutida."""

    def __init__(self):
        super().__init__("models.json ainda não publicado no GitHub; usando a lista embutida")


def fetch_recommendations(timeout: float = 15) -> dict:
    req = urllib.request.Request(MODELS_URL, headers={
        "User-Agent": f"{APP_NAME}/{VERSION} (+{REPO_URL})",
        "Accept": "application/json",
        "Cache-Control": "no-cache",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise RecommendationsMissing() from None
        raise ApiError(f"lista recomendada indisponível (HTTP {exc.code})") from None
    except urllib.error.URLError as exc:
        raise ApiError(f"sem conexão com o GitHub ({exc.reason})") from None
    except (TimeoutError, OSError) as exc:
        raise ApiError(f"falha ao baixar a lista recomendada ({exc})") from None
    except ValueError:
        raise ApiError("lista recomendada inválida") from None
    recs = _clean_recommendations(data)
    if not recs:
        raise ApiError("lista recomendada sem provedores válidos")
    return recs


def fetch_models(pid: str, api_key: str, base_url: Optional[str] = None,
                 timeout: float = 30) -> List[ModelInfo]:
    provider = PROVIDERS[pid]
    url = (base_url or provider.base_url).rstrip("/") + "/models"
    if provider.local:
        timeout = min(timeout, 5)   # localhost: se não respondeu logo, está parado
    with _request(provider, url, api_key, None, timeout) as resp:
        body = resp.read().decode("utf-8", "replace")
    try:
        models = _parse_models(pid, json.loads(body))
    except ValueError:
        raise ApiError(f"resposta inválida do {provider.name} ao listar modelos") from None
    if not models:
        raise ApiError(f"o {provider.name} não devolveu nenhum modelo")
    return models


def fetch_update(config, providers: Optional[List[str]] = None,
                 recommendations: bool = True) -> CatalogUpdate:
    """Busca recomendações e listas na rede. Pode demorar: rode numa thread.

    providers=None consulta todos; uma lista vazia não consulta nenhum."""
    upd = CatalogUpdate()
    if recommendations:
        upd.recommendations_checked = True
        try:
            upd.recommendations = fetch_recommendations()
        except RecommendationsMissing:
            upd.recommendations_missing = True
        except ApiError as exc:
            upd.errors["recommendations"] = str(exc)
    for pid in (list(PROVIDERS) if providers is None else providers):
        if not local_list_wanted(config, pid):
            continue
        key = config.api_key(pid)
        if PROVIDERS[pid].models_need_key and not key:
            upd.skipped.append(pid)
            continue
        try:
            upd.lists[pid] = fetch_models(pid, key, config.base_url(pid))
        except ApiError as exc:
            upd.errors[pid] = str(exc)
    return upd


# ---------------------------------------------------------------------------
# Conferência da configuração
# ---------------------------------------------------------------------------
def check_models(config, catalog: ModelCatalog) -> List[ModelChange]:
    """Compara a configuração com o catálogo atualizado.

    - Modo recomendado: registra quando o padrão mudou (já vale sozinho).
    - Modelo escolhido à mão que sumiu do provedor: avisa uma única vez,
      sugerindo o substituto (models.json) ou o padrão.
    O chamador deve salvar a configuração depois.
    """
    changes: List[ModelChange] = []
    for pid in PROVIDERS:
        if not local_list_wanted(config, pid):
            continue
        if config.model_auto(pid):
            new = catalog.default_model(pid)
            last = config.get(f"{pid}_model_last") or ""
            if last and last != new:
                changes.append(ModelChange(pid, "default-updated", last, new))
            config[f"{pid}_model_last"] = new
        else:
            model = (config.get(f"{pid}_model") or "").strip()
            if (model and catalog.is_available(pid, model) is False
                    and config.get(f"{pid}_model_warned") != model):
                changes.append(ModelChange(pid, "model-unavailable", model,
                                           catalog.replacement_for(pid, model)))
                config[f"{pid}_model_warned"] = model
    return changes
