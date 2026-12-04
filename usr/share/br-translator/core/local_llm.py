# -*- coding: utf-8 -*-
"""
IA local do BR-translator (sem dependência de GTK).

Traduz no próprio computador, sem internet e sem enviar o texto para fora,
usando um servidor compatível com a API da OpenAI rodando em 127.0.0.1:

  * "managed" (padrão): o app inicia e para sozinho o ``llama-server`` do
    llama.cpp, com um modelo GGUF baixado para
    ~/.local/share/br-translator/models;
  * "server": um servidor que o usuário já mantém (Ollama, LM Studio, um
    llama-server próprio...). O app só conversa com o endereço informado.

Por que dá para rodar o Gemma 4 26B A4B numa GPU de 4 a 8 GB
------------------------------------------------------------
O 26B A4B é um modelo Mixture-of-Experts: tem ~25 bilhões de parâmetros, mas
só ~4 bilhões são usados em cada token (8 de 128 especialistas por camada).
O arquivo Q4_K_M tem ~17 GB e não cabe numa GPU de 8 GB, mas os pesos dos
especialistas (~86% do arquivo) podem ficar na RAM, processados pela CPU,
enquanto atenção, especialista compartilhado e cache KV ficam na GPU. O
llama.cpp faz isso com ``--n-cpu-moe N`` (os especialistas das N primeiras
camadas ficam na CPU). Como cada token lê só uma fatia pequena dos
especialistas, a velocidade continua aceitável para tradução.

Custo dessa estratégia: RAM. Com 8 GB de VRAM, ~12 GB do modelo ficam na RAM
(recomendado: 24-32 GB no total); com 4 GB de VRAM, praticamente todos os
especialistas vão para a RAM (~16 GB; recomendado 32 GB). Sem RAM suficiente,
make_plan() indica o IQ4_XS (menor) ou o Gemma 4 E4B, que cabe inteiro na GPU.

As estimativas de memória aqui são aproximadas (medidas publicadas e a
proporção dos tensores no GGUF); o "Verificar este computador" mostra o
plano e a linha de comando exata, que pode ser ajustada com argumentos
extras.

Licença: GPL-3.0-or-later
"""

from __future__ import annotations

import atexit
import json
import os
import re
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .translator import (APP_NAME, DATA_DIR, NO_PROXY_OPENER, REPO_URL, VERSION, ApiError,
                         Cancelled, _xdg)

GB = 1024 ** 3
MODELS_DIR = DATA_DIR / "models"
CACHE_DIR = _xdg("XDG_CACHE_HOME", ".cache") / "br-translator"
LOG_FILE = CACHE_DIR / "llama-server.log"
PID_FILE = CACHE_DIR / "llama-server.pid"

DEFAULT_PORT = 18080          # porta do servidor gerenciado (longe da 8080 padrão)
HOST = "127.0.0.1"            # nunca expõe o servidor na rede
THINKING_OFF = {"enable_thinking": False}   # tradução não precisa de raciocínio

DEBUG = bool(os.environ.get("BR_TRANSLATOR_DEBUG"))


def _log(msg: str) -> None:
    if DEBUG:
        print(f"[{APP_NAME}] local: {msg}", flush=True)


# ---------------------------------------------------------------------------
# Modelos sugeridos
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class LocalModel:
    id: str            # apelido no servidor (--alias) e no seletor de modelos
    name: str
    repo: str          # repositório no Hugging Face
    filename: str
    size: int          # bytes (tamanho do arquivo publicado)
    moe: bool
    layers: int        # camadas (o valor real é lido do GGUF quando possível)
    summary: str
    # Memória recomendada em GB (mínimo–ideal). Conferida com make_plan(): no
    # "ideal" o plano dá "viável"; no mínimo, ao menos "no limite".
    vram_min: int = 0
    vram_rec: int = 0
    ram_min: int = 0
    ram_rec: int = 0

    @property
    def requirements(self) -> str:
        """Ex.: 'VRAM 4–8 GB · RAM 24–32 GB'."""
        def rng(lo, hi):
            return f"{hi} GB" if not lo or lo == hi else f"{lo}–{hi} GB"
        return f"VRAM {rng(self.vram_min, self.vram_rec)} · RAM {rng(self.ram_min, self.ram_rec)}"

    @property
    def label(self) -> str:
        """Nome com a memória recomendada, para listas e menus."""
        return f"{self.name} — {self.requirements}"

    @property
    def url(self) -> str:
        return f"https://huggingface.co/{self.repo}/resolve/main/{self.filename}"

    @property
    def path(self) -> Path:
        return MODELS_DIR / self.filename

    @property
    def installed(self) -> bool:
        try:
            return self.path.is_file() and self.path.stat().st_size >= self.size * 0.98
        except OSError:
            return False


# Quantizações do bartowski (llama.cpp b8746, imatrix). Ordem = preferência
# (qualidade); recommend() escolhe o melhor que cabe no computador.
PRESETS: List[LocalModel] = [
    LocalModel(
        id="gemma-4-26b-a4b", name="Gemma 4 26B A4B (Q4_K_M)",
        repo="bartowski/google_gemma-4-26B-A4B-it-GGUF",
        filename="google_gemma-4-26B-A4B-it-Q4_K_M.gguf",
        size=17_040_000_000, moe=True, layers=30,
        summary="Melhor qualidade. MoE: os especialistas ficam na RAM e o resto na GPU",
        vram_min=4, vram_rec=8, ram_min=24, ram_rec=32),
    LocalModel(
        id="gemma-4-26b-a4b-iq4xs", name="Gemma 4 26B A4B (IQ4_XS)",
        repo="bartowski/google_gemma-4-26B-A4B-it-GGUF",
        filename="google_gemma-4-26B-A4B-it-IQ4_XS.gguf",
        size=14_210_000_000, moe=True, layers=30,
        summary="Quase a mesma qualidade do Q4_K_M, com ~3 GB a menos de RAM",
        vram_min=4, vram_rec=8, ram_min=16, ram_rec=24),
    LocalModel(
        id="gemma-4-e4b", name="Gemma 4 E4B (Q4_K_M)",
        repo="bartowski/google_gemma-4-E4B-it-GGUF",
        filename="google_gemma-4-E4B-it-Q4_K_M.gguf",
        size=5_410_000_000, moe=False, layers=42,
        summary="Leve e rápido: cabe inteiro numa GPU de 8 GB; qualidade menor que o 26B",
        vram_min=6, vram_rec=8, ram_min=8, ram_rec=8),
    LocalModel(
        id="gemma-4-e2b", name="Gemma 4 E2B (Q4_K_M)",
        repo="bartowski/google_gemma-4-E2B-it-GGUF",
        filename="google_gemma-4-E2B-it-Q4_K_M.gguf",
        size=3_220_000_000, moe=False, layers=35,
        summary="O mais leve: para GPUs de 4 GB ou PCs modestos; bom para textos simples",
        vram_min=4, vram_rec=6, ram_min=8, ram_rec=8),
]
PRESETS_BY_ID: Dict[str, LocalModel] = {m.id: m for m in PRESETS}
AUTO = "auto"


def preset(model_id: str) -> Optional[LocalModel]:
    return PRESETS_BY_ID.get((model_id or "").strip())


def human_size(n: float) -> str:
    """Tamanho em GB/MB decimais (como o Hugging Face mostra)."""
    if n >= 1e9:
        return f"{n / 1e9:.1f} GB".replace(".", ",")
    return f"{n / 1e6:.0f} MB"


# ---------------------------------------------------------------------------
# GGUF: lê só os metadados necessários (arquitetura, camadas, especialistas)
# ---------------------------------------------------------------------------
_GGUF_SCALARS = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?",
                 10: "Q", 11: "q", 12: "d"}


def gguf_info(path, wanted: Tuple[str, ...] = ("block_count", "expert_count",
                                               "expert_used_count", "context_length")) -> dict:
    """{'architecture': 'gemma4', 'block_count': 30, 'expert_count': 128, ...}

    Para ao chegar nos dados do tokenizador (arrays enormes) ou quando já tem
    tudo. Arquivo inválido devolve {}."""
    out: dict = {}
    try:
        with open(path, "rb") as fh:
            if fh.read(4) != b"GGUF":
                return {}
            version, = struct.unpack("<I", fh.read(4))
            if version < 2:
                return {}
            _n_tensors, n_kv = struct.unpack("<QQ", fh.read(16))

            def read_str() -> str:
                n, = struct.unpack("<Q", fh.read(8))
                if n > 1 << 20:
                    raise ValueError("string grande demais")
                return fh.read(n).decode("utf-8", "replace")

            def read_value(vtype: int):
                if vtype in _GGUF_SCALARS:
                    fmt = "<" + _GGUF_SCALARS[vtype]
                    return struct.unpack(fmt, fh.read(struct.calcsize(fmt)))[0]
                if vtype == 8:
                    return read_str()
                if vtype == 9:
                    itype, count = struct.unpack("<IQ", fh.read(12))
                    if itype in _GGUF_SCALARS:
                        fh.seek(struct.calcsize("<" + _GGUF_SCALARS[itype]) * count, 1)
                    else:
                        for _ in range(count):
                            read_value(itype)
                    return None
                raise ValueError(f"tipo GGUF desconhecido {vtype}")

            for _ in range(min(n_kv, 4096)):
                key = read_str()
                vtype, = struct.unpack("<I", fh.read(4))
                if key.startswith("tokenizer."):
                    break
                value = read_value(vtype)
                if key == "general.architecture":
                    out["architecture"] = value
                elif "." in key:
                    suffix = key.split(".", 1)[1]
                    if suffix in wanted and isinstance(value, int):
                        out[suffix] = value
                if "architecture" in out and all(w in out for w in wanted):
                    break
    except (OSError, ValueError, struct.error):
        return out
    return out


# ---------------------------------------------------------------------------
# Hardware
# ---------------------------------------------------------------------------
@dataclass
class Gpu:
    name: str
    vendor: str                 # "nvidia" | "amd" | "intel"
    vram_total: int             # bytes
    vram_free: Optional[int] = None

    @property
    def usable(self) -> int:
        """VRAM disponível para o modelo (o desktop também usa a GPU)."""
        if self.vram_free is not None:
            return self.vram_free
        return max(0, self.vram_total - int(0.6 * GB))


@dataclass
class Hardware:
    gpus: List[Gpu] = field(default_factory=list)
    ram_total: int = 0
    ram_available: int = 0
    cpu_threads: int = 1
    cpu_cores: int = 1

    @property
    def gpu(self) -> Optional[Gpu]:
        return max(self.gpus, key=lambda g: g.vram_total) if self.gpus else None


def _run(cmd: List[str], timeout: float = 8) -> str:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                             stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ""
    return (res.stdout or "") + (res.stderr or "")


def _nvidia_gpus() -> List[Gpu]:
    if not shutil.which("nvidia-smi"):
        return []
    out = _run(["nvidia-smi", "--query-gpu=name,memory.total,memory.free",
                "--format=csv,noheader,nounits"])
    gpus = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 3 and parts[1].isdigit():
            free = int(parts[2]) * 1024 ** 2 if parts[2].isdigit() else None
            gpus.append(Gpu(parts[0], "nvidia", int(parts[1]) * 1024 ** 2, free))
    return gpus


def _drm_gpus() -> List[Gpu]:
    """GPUs AMD (amdgpu) pelo sysfs, sem precisar do rocm-smi."""
    gpus = []
    base = Path("/sys/class/drm")
    try:
        cards = sorted(p for p in base.glob("card[0-9]*") if "-" not in p.name)
    except OSError:
        return gpus
    for card in cards:
        dev = card / "device"
        try:
            vendor = (dev / "vendor").read_text().strip()
            total = int((dev / "mem_info_vram_total").read_text())
        except (OSError, ValueError):
            continue
        if vendor != "0x1002" or total < 1 * GB:   # ignora iGPU com "VRAM" pequena
            continue
        used = None
        try:
            used = int((dev / "mem_info_vram_used").read_text())
        except (OSError, ValueError):
            pass
        name = "GPU AMD"
        try:
            name = (dev / "product_name").read_text().strip() or name
        except OSError:
            pass
        gpus.append(Gpu(name, "amd", total, total - used if used is not None else None))
    return gpus


def _meminfo() -> Tuple[int, int]:
    total = avail = 0
    try:
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    total = int(line.split()[1]) * 1024
                elif line.startswith("MemAvailable:"):
                    avail = int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return total, avail


def _physical_cores() -> int:
    cores = set()
    phys = core = None
    try:
        with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("physical id"):
                    phys = line.split(":", 1)[1].strip()
                elif line.startswith("core id"):
                    core = line.split(":", 1)[1].strip()
                elif not line.strip():
                    if core is not None:
                        cores.add((phys, core))
                    phys = core = None
    except OSError:
        pass
    return len(cores) or max(1, (os.cpu_count() or 2) // 2)


_hw_cache: Optional[Tuple[float, Hardware]] = None


def detect_hardware(refresh: bool = False) -> Hardware:
    """GPU (NVIDIA pelo nvidia-smi, AMD pelo sysfs), RAM e núcleos. Cache de 30 s."""
    global _hw_cache
    if not refresh and _hw_cache and time.monotonic() - _hw_cache[0] < 30:
        return _hw_cache[1]
    total, avail = _meminfo()
    gpus = _nvidia_gpus() + _drm_gpus()
    if SERVER.running or detached_server():
        # A VRAM livre agora já desconta o nosso próprio servidor: o plano
        # (para reiniciar com outro modelo) usa a VRAM total.
        for g in gpus:
            g.vram_free = None
    hw = Hardware(gpus=gpus, ram_total=total, ram_available=avail,
                  cpu_threads=os.cpu_count() or 1, cpu_cores=_physical_cores())
    _hw_cache = (time.monotonic(), hw)
    return hw


# ---------------------------------------------------------------------------
# Plano de execução (quanto vai para a GPU e quanto fica na RAM)
# ---------------------------------------------------------------------------
# Proporções medidas no Gemma 4 26B A4B Q4_K_M (log de carga do llama.cpp):
# especialistas ~86% do arquivo (~0,48 GB por camada), embeddings ~3,5% (ficam
# na RAM) e o resto (atenção, especialista compartilhado, saída) ~10,5%.
MOE_EXPERT_FRACTION = 0.86
MOE_EMBED_FRACTION = 0.035
MOE_SHARED_FRACTION = 1 - MOE_EXPERT_FRACTION - MOE_EMBED_FRACTION
KV_GB_PER_1K = 0.03           # Gemma 4 usa janela deslizante: cache KV pequeno
SAFETY_GB = 0.4
SYSTEM_RAM_GB = 4.0           # reservado para o sistema e os outros programas


@dataclass
class LaunchPlan:
    alias: str
    path: Path
    size: int
    moe: bool
    layers: int
    ctx: int
    gpu_layers: int = 0        # -ngl
    cpu_moe: int = 0           # --n-cpu-moe (só MoE)
    vram_needed: float = 0.0   # GB
    ram_needed: float = 0.0    # GB
    verdict: str = "ok"        # "ok" | "limite" | "inviavel"
    notes: List[str] = field(default_factory=list)
    speed: str = ""
    slow: bool = False         # modelo denso só em parte (ou nada) na GPU
    gpu_fraction: float = 0.0  # fração das camadas na GPU (densos)

    @property
    def verdict_label(self) -> str:
        return {"ok": "viável", "limite": "viável, no limite",
                "inviavel": "inviável neste computador"}[self.verdict]

    def args(self, binary: "ServerBinary", port: int, threads: int,
             extra: str = "") -> List[str]:
        cmd = [binary.path, "-m", str(self.path), "--alias", self.alias,
               "--host", HOST, "--port", str(port), "-c", str(self.ctx),
               "-np", "1", "-ngl", str(self.gpu_layers), "-t", str(max(1, threads))]
        if binary.has("--jinja"):
            cmd.append("--jinja")
        if binary.has("--chat-template-kwargs"):
            cmd += ["--chat-template-kwargs", json.dumps(THINKING_OFF)]
        if self.moe and self.cpu_moe > 0 and self.gpu_layers > 0:
            if binary.has("--n-cpu-moe"):
                cmd += ["--n-cpu-moe", str(self.cpu_moe)]
            else:  # llama.cpp antigo: mesma coisa com --override-tensor
                layers = "|".join(str(i) for i in range(self.cpu_moe))
                cmd += ["-ot", rf"blk\.({layers})\.ffn_(up|down|gate)_exps\.=CPU"]
        if extra.strip():
            try:
                cmd += shlex.split(extra)
            except ValueError:
                pass
        return cmd


def make_plan(hw: Hardware, model_path, alias: str = "", size: int = 0,
              moe: Optional[bool] = None, layers: int = 0, ctx: int = 0) -> LaunchPlan:
    """Calcula -ngl / --n-cpu-moe para caber na VRAM e avalia a RAM.

    model_path pode ainda não existir (plano antes do download): nesse caso
    vale o size/moe/layers informados (do preset)."""
    path = Path(model_path)
    info: dict = {}
    if path.is_file():
        real = path.stat().st_size
        if not size or real >= size * 0.9:   # arquivo completo, não um resto qualquer
            size = real
            info = gguf_info(path)
    moe = bool(info.get("expert_count", 0) > 1) if info else bool(moe)
    layers = int(info.get("block_count") or layers or 32)
    alias = alias or path.stem.lower()

    F = size / GB
    gpu = hw.gpu
    budget = (gpu.usable / GB - SAFETY_GB) if gpu else 0.0
    if not ctx:
        ctx = 8192 if budget >= 4.5 or not gpu else 4096
    kv = KV_GB_PER_1K * ctx / 1024
    compute = 0.6 if ctx <= 4096 else 0.8
    plan = LaunchPlan(alias=alias, path=path, size=size, moe=moe, layers=layers, ctx=ctx)
    minimum_vram = 0.0

    if moe:
        expert_layer = F * MOE_EXPERT_FRACTION / layers
        fixed = F * MOE_SHARED_FRACTION + kv + compute
        minimum_vram = fixed
        if gpu and budget >= fixed:
            on_gpu = min(layers, int((budget - fixed) / expert_layer))
            plan.gpu_layers = 999
            plan.cpu_moe = layers - on_gpu
            plan.vram_needed = fixed + on_gpu * expert_layer
            plan.ram_needed = F * MOE_EMBED_FRACTION + plan.cpu_moe * expert_layer + 1.0
            if plan.cpu_moe == 0:
                plan.speed = "rápido: tudo na GPU (dezenas de tokens/s)"
            else:
                plan.speed = ("~10-25 tokens/s: especialistas de "
                              f"{plan.cpu_moe} de {layers} camadas na RAM "
                              "(depende da velocidade da RAM e da CPU)")
        else:
            plan.gpu_layers = 0
            plan.ram_needed = F + kv + 1.5
            plan.speed = "~5-8 tokens/s: só na CPU"
            plan.notes.append("Sem GPU utilizável (ou com pouca VRAM livre): roda só na CPU.")
    else:
        per_layer = F * 0.92 / layers
        minimum_vram = kv + compute + per_layer
        if gpu and F + kv + compute <= budget:
            plan.gpu_layers = 999
            plan.vram_needed = F + kv + compute
            plan.ram_needed = 1.0
            plan.speed = "rápido: tudo na GPU (dezenas de tokens/s)"
        elif gpu and budget > kv + compute + per_layer:
            plan.gpu_layers = max(0, min(layers, int((budget - kv - compute) / per_layer)))
            plan.vram_needed = kv + compute + plan.gpu_layers * per_layer
            plan.ram_needed = F - plan.gpu_layers * per_layer + 1.0
            plan.speed = f"mais lento: {plan.gpu_layers} de {layers} camadas na GPU"
            plan.slow, plan.gpu_fraction = True, plan.gpu_layers / layers
        else:
            plan.gpu_layers = 0
            plan.ram_needed = F + kv + 1.0
            plan.speed = "lento: só na CPU (poucos tokens/s)"
            plan.slow = True

    ram_total = hw.ram_total / GB
    if ram_total and plan.ram_needed > ram_total - 2:
        plan.verdict = "inviavel"
        plan.notes.append(f"Precisa de ~{plan.ram_needed:.0f} GB de RAM para o modelo; "
                          f"o computador tem {ram_total:.0f} GB.")
    elif ram_total and plan.ram_needed > ram_total - SYSTEM_RAM_GB - 2:
        plan.verdict = "limite"
        plan.notes.append(f"Usa ~{plan.ram_needed:.0f} de {ram_total:.0f} GB de RAM: "
                          "feche programas pesados enquanto traduz.")
    if gpu and plan.gpu_layers and budget - minimum_vram < 0.3:
        # Nem o mínimo (sem nenhum especialista/camada a mais na GPU) sobra folga.
        plan.verdict = "limite" if plan.verdict == "ok" else plan.verdict
        plan.notes.append("A VRAM livre mal comporta o mínimo; feche programas que usam "
                          "a GPU (navegador, jogos) ou reduza o contexto.")
    if info and info.get("architecture") and not str(info["architecture"]).startswith("gemma"):
        plan.notes.append(f"Arquitetura {info['architecture']}: as estimativas valem para o Gemma 4.")
    return plan


def plan_for_preset(hw: Hardware, model: LocalModel, ctx: int = 0) -> LaunchPlan:
    return make_plan(hw, model.path, alias=model.id, size=model.size, moe=model.moe,
                     layers=model.layers, ctx=ctx)


def recommend(hw: Hardware, ctx: int = 0) -> List[Tuple[LocalModel, LaunchPlan]]:
    """Presets com o plano de cada um; o primeiro é o recomendado.

    Ordem: melhor veredito; depois, quem roda bem (inteiro na GPU, ou MoE com
    os especialistas na RAM) na ordem de qualidade dos PRESETS; por último os
    densos que não cabem na GPU, com mais camadas na GPU primeiro (um E2B quase
    todo na GPU é mais útil que um E4B pela metade)."""
    rank = {"ok": 0, "limite": 1, "inviavel": 2}
    items = [(i, m, plan_for_preset(hw, m, ctx)) for i, m in enumerate(PRESETS)]
    items.sort(key=lambda it: (rank[it[2].verdict], it[2].slow,
                               -it[2].gpu_fraction if it[2].slow else it[0]))
    return [(m, p) for _i, m, p in items]


def recommended_preset(hw: Optional[Hardware] = None) -> LocalModel:
    return recommend(hw or detect_hardware())[0][0]


# ---------------------------------------------------------------------------
# Programa llama-server
# ---------------------------------------------------------------------------
@dataclass
class ServerBinary:
    path: str
    version: str = ""
    help_text: str = ""

    def has(self, flag: str) -> bool:
        return not self.help_text or flag in self.help_text

    @property
    def display(self) -> str:
        return f"{self.path}" + (f" ({self.version})" if self.version else "")


_SERVER_CANDIDATES = (
    "~/.local/bin/llama-server", "/usr/local/bin/llama-server", "/usr/bin/llama-server",
    "/opt/llama.cpp/llama-server", "/opt/llama.cpp/bin/llama-server",
    "/usr/lib/llama.cpp/llama-server", "~/llama.cpp/build/bin/llama-server",
)
_binary_cache: Dict[str, Optional[ServerBinary]] = {}


def find_llama_server(custom: str = "", refresh: bool = False) -> Optional[ServerBinary]:
    key = custom or ""
    if not refresh and key in _binary_cache:
        return _binary_cache[key]
    candidates = [custom] if custom else []
    if not custom:
        found = shutil.which("llama-server")
        candidates += ([found] if found else []) + list(_SERVER_CANDIDATES)
    result = None
    for cand in candidates:
        path = os.path.expanduser(cand)
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            ver = _run([path, "--version"], timeout=10)
            m = re.search(r"version:\s*(\S+(?:\s*\([0-9a-f]+\))?)", ver)
            result = ServerBinary(path, m.group(1) if m else "",
                                  _run([path, "--help"], timeout=10))
            break
    _binary_cache[key] = result
    return result


def llama_install_help() -> Tuple[str, str]:
    """(texto explicativo, comando sugerido) para instalar o llama.cpp."""
    distro = ""
    try:
        text = Path("/etc/os-release").read_text()
        m = re.search(r'^ID_LIKE="?([^"\n]+)', text, re.M) or re.search(r'^ID="?([^"\n]+)', text, re.M)
        distro = m.group(1) if m else ""
    except OSError:
        pass
    if "arch" in distro:
        cmd = "yay -S llama.cpp-vulkan"
        text = ("Instale o llama.cpp pelo AUR. Pacotes: llama.cpp-cuda (NVIDIA), "
                "llama.cpp-hip (AMD com ROCm) ou llama.cpp-vulkan (qualquer GPU).")
    else:
        cmd = "https://github.com/ggml-org/llama.cpp/releases/latest"
        text = ("Baixe na página de releases do llama.cpp o arquivo "
                "“…-bin-ubuntu-vulkan-x64.zip” (funciona em NVIDIA, AMD e Intel), "
                "extraia e copie o llama-server para ~/.local/bin, ou informe o "
                "caminho nas Preferências. O Gemma 4 exige um llama.cpp recente.")
    return text, cmd


# ---------------------------------------------------------------------------
# Conversa com o servidor (health, modelos)
# ---------------------------------------------------------------------------
def root_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    return base[:-3] if base.endswith("/v1") else base


def _get_json(url: str, timeout: float = 3):
    req = urllib.request.Request(url, headers={
        "User-Agent": f"{APP_NAME}/{VERSION} (+{REPO_URL})", "Accept": "application/json"})
    with NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8", "replace") or "null")


def server_status(base_url: str, timeout: float = 2) -> str:
    """'ready', 'loading' (llama-server carregando o modelo) ou 'down'."""
    try:
        status, _ = _get_json(root_url(base_url) + "/health", timeout)
        return "ready" if status == 200 else "loading"
    except urllib.error.HTTPError as exc:
        if exc.code == 503:
            return "loading"
        if exc.code == 404:   # Ollama/LM Studio não têm /health: tenta /v1/models
            return "ready" if served_models(base_url, timeout) else "down"
        return "down"
    except (urllib.error.URLError, OSError, ValueError):
        return "down"


def served_models(base_url: str, timeout: float = 3) -> List[str]:
    try:
        _status, data = _get_json(base_url.rstrip("/") + "/models", timeout)
    except (urllib.error.URLError, OSError, ValueError):
        return []
    items = data.get("data", []) if isinstance(data, dict) else []
    return [str(i["id"]) for i in items if isinstance(i, dict) and i.get("id")]


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((HOST, port)) == 0


# ---------------------------------------------------------------------------
# Servidor gerenciado
# ---------------------------------------------------------------------------
_FRIENDLY_ERRORS = [
    (r"unknown (model )?architecture",
     "Este llama.cpp é antigo demais para o Gemma 4: atualize o llama.cpp."),
    (r"out of memory|cudaMalloc failed|ErrorOutOfDeviceMemory|failed to allocate|OOM",
     "Faltou memória de vídeo: reduza o contexto, use o modelo IQ4_XS ou "
     "aumente --n-cpu-moe nos argumentos extras."),
    (r"address already in use|couldn't bind|failed to bind",
     "A porta do servidor local já está em uso por outro programa."),
    (r"invalid argument|unknown argument|error: unrecognized",
     "Este llama.cpp não aceita um dos argumentos usados: atualize o llama.cpp "
     "ou revise os argumentos extras."),
    (r"failed to load model|error loading model|failed to open",
     "O llama.cpp não conseguiu abrir o modelo (arquivo incompleto ou corrompido?)."),
]


def friendly_error(log: str) -> str:
    for pattern, message in _FRIENDLY_ERRORS:
        if re.search(pattern, log, re.I):
            return message
    return "O servidor de IA local parou ao iniciar."


class LocalServer:
    """Um llama-server iniciado pelo app (no máximo um por processo)."""

    def __init__(self):
        self._lock = threading.RLock()
        self.proc: Optional[subprocess.Popen] = None
        self.plan: Optional[LaunchPlan] = None
        self.port = DEFAULT_PORT
        self.command: List[str] = []
        self.keep_running = False

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    @property
    def base_url(self) -> str:
        return f"http://{HOST}:{self.port}/v1"

    def start(self, binary: ServerBinary, plan: LaunchPlan, port: int, threads: int,
              extra: str = "") -> None:
        with self._lock:
            self.stop()
            if port_in_use(port):
                raise ApiError(f"A porta {port} já está em uso. Escolha outra porta ou "
                               "pare o programa que a usa.")
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            self.command = plan.args(binary, port, threads, extra)
            _log("iniciando: " + shlex.join(self.command))
            log = open(LOG_FILE, "w", encoding="utf-8")
            try:
                log.write("$ " + shlex.join(self.command) + "\n\n")
                log.flush()
                self.proc = subprocess.Popen(self.command, stdin=subprocess.DEVNULL,
                                             stdout=log, stderr=subprocess.STDOUT,
                                             start_new_session=True)
            except OSError as exc:
                raise ApiError(f"Não foi possível iniciar o llama-server: {exc}") from None
            finally:
                log.close()
            self.plan, self.port = plan, port
            try:
                PID_FILE.write_text(json.dumps({"pid": self.proc.pid, "port": port,
                                                "alias": plan.alias}))
            except OSError:
                pass

    def wait_ready(self, timeout: float = 900,
                   is_cancelled: Optional[Callable[[], bool]] = None,
                   on_status: Optional[Callable[[str], None]] = None) -> None:
        """Espera o modelo carregar (17 GB num HD lento podem levar minutos)."""
        start = time.monotonic()
        last = ""
        while True:
            if is_cancelled and is_cancelled():
                raise Cancelled()
            if not self.running:
                tail = self.log_tail()
                raise ApiError(friendly_error(tail) + f"\nRegistro: {LOG_FILE}")
            status = server_status(self.base_url, timeout=2)
            if status == "ready":
                return
            if status != last and on_status:
                on_status("Carregando o modelo na memória…" if status == "loading"
                          else "Iniciando o servidor de IA local…")
            last = status
            if time.monotonic() - start > timeout:
                self.stop()
                raise ApiError("O servidor de IA local demorou demais para carregar o modelo.")
            time.sleep(0.5)

    def stop(self, timeout: float = 10) -> None:
        with self._lock:
            proc, self.proc = self.proc, None
            if proc is None or proc.poll() is not None:
                return
            _log(f"parando pid {proc.pid}")
            try:
                proc.terminate()
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            except OSError:
                pass
            _clear_pid_file(proc.pid)

    @staticmethod
    def log_tail(lines: int = 40) -> str:
        try:
            text = LOG_FILE.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return "\n".join(text.splitlines()[-lines:])


def _clear_pid_file(pid: Optional[int] = None) -> None:
    try:
        data = json.loads(PID_FILE.read_text())
        if pid is None or data.get("pid") == pid:
            PID_FILE.unlink()
    except (OSError, ValueError):
        pass


def detached_server() -> Optional[dict]:
    """llama-server deixado rodando por uma execução anterior do app."""
    try:
        data = json.loads(PID_FILE.read_text())
        pid = int(data["pid"])
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ")
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return data if b"llama-server" in cmdline else None


def stop_detached() -> bool:
    data = detached_server()
    if not data:
        return False
    try:
        os.kill(int(data["pid"]), signal.SIGTERM)
    except OSError:
        return False
    _clear_pid_file(int(data["pid"]))
    return True


SERVER = LocalServer()


@atexit.register
def _stop_on_exit() -> None:
    if SERVER.running and not SERVER.keep_running:
        SERVER.stop(timeout=5)


# ---------------------------------------------------------------------------
# Configuração → modelo e servidor
# ---------------------------------------------------------------------------
_auto_choice = ""   # modelo escolhido no modo automático (resolvido ao iniciar)


def selected_model(config, hw: Optional[Hardware] = None) -> Tuple[str, Path, Optional[LocalModel]]:
    """(apelido, caminho do .gguf, preset ou None) conforme as Preferências."""
    custom = (config.get("local_model_file") or "").strip()
    if custom:
        path = Path(os.path.expanduser(custom))
        return path.stem.lower(), path, None
    pid = config.get("local_preset") or AUTO
    model = preset(pid)
    if model is None:   # automático: o melhor para este computador
        model = PRESETS_BY_ID[auto_choice(hw, refresh=True)]
    return model.id, model.path, model


def auto_choice(hw: Optional[Hardware] = None, refresh: bool = False) -> str:
    """Modelo do modo automático: o recomendado para este computador, mas um
    já baixado que rode (viável ou no limite) tem preferência sobre baixar
    outro. Calculado uma vez e guardado (detectar a GPU leva ~0,1 s)."""
    global _auto_choice
    if _auto_choice and not refresh:
        return _auto_choice
    ranked = recommend(hw or detect_hardware())
    usable = [m for m, p in ranked if m.installed and p.verdict != "inviavel"]
    _auto_choice = (usable[0] if usable else ranked[0][0]).id
    return _auto_choice


def current_alias(config) -> str:
    """Apelido do modelo gerenciado, sem detectar hardware (rápido, para a interface)."""
    custom = (config.get("local_model_file") or "").strip()
    if custom:
        return Path(os.path.expanduser(custom)).stem.lower()
    model = preset(config.get("local_preset") or AUTO)
    if model:
        return model.id
    return auto_choice()


def plan_from_config(config, hw: Optional[Hardware] = None) -> LaunchPlan:
    hw = hw or detect_hardware()
    alias, path, model = selected_model(config, hw)
    ctx = int(config.get("local_ctx") or 0)
    if model:
        return plan_for_preset(hw, model, ctx)
    return make_plan(hw, path, alias=alias, ctx=ctx)


def ensure_server(config, is_cancelled: Optional[Callable[[], bool]] = None,
                  on_status: Optional[Callable[[str], None]] = None) -> str:
    """Garante o servidor gerenciado pronto com o modelo escolhido.

    Devolve o apelido do modelo. Não faz nada (além de conferir) no modo
    "server". Pode demorar: rode fora da thread da interface."""
    base = config.base_url("local")
    if config.get("local_backend", "managed") != "managed":
        if server_status(base) == "down":
            raise ApiError(f"Nenhum servidor de IA local respondendo em {base}. "
                           "Abra o Ollama/LM Studio ou confira o endereço nas Preferências.")
        return config.model("local")

    hw = detect_hardware()
    alias, path, _model = selected_model(config, hw)
    port = int(config.get("local_port") or DEFAULT_PORT)
    SERVER.keep_running = bool(config.get("local_keep_running"))

    status = server_status(base)
    if status != "down":
        if status == "loading" and SERVER.running:
            SERVER.wait_ready(is_cancelled=is_cancelled, on_status=on_status)
        served = served_models(base)
        if alias in served or (not served and status == "ready"):
            return alias
        ours = SERVER.running or (detached_server() or {}).get("port") == port
        if not ours:
            raise ApiError(f"A porta {port} já tem outro servidor ({', '.join(served) or '?'}). "
                           "Mude a porta nas Preferências ou use o modo “servidor próprio”.")
        if on_status:
            on_status("Trocando o modelo da IA local…")
        SERVER.stop()
        stop_detached()
        for _ in range(20):
            if not port_in_use(port):
                break
            time.sleep(0.25)

    binary = find_llama_server(config.get("local_server_path", ""))
    if binary is None:
        text, cmd = llama_install_help()
        raise ApiError(f"llama-server (llama.cpp) não encontrado. {text} ({cmd})")
    if not path.is_file():
        raise ApiError(f"O modelo {alias} ainda não foi baixado: use Preferências → "
                       "IA local → Baixar, ou br-translator --cli --ia-local-baixar.")
    plan = plan_from_config(config, hw)
    if on_status:
        on_status(f"Iniciando a IA local ({alias})…")
    threads = hw.cpu_cores if plan.cpu_moe or not plan.gpu_layers else min(hw.cpu_cores, 4)
    SERVER.start(binary, plan, port, threads, config.get("local_extra_args", ""))
    SERVER.wait_ready(is_cancelled=is_cancelled, on_status=on_status)
    return alias


def request_extras(config) -> dict:
    """Campos extras do pedido de tradução para servidores locais.

    chat_template_kwargs desliga o "modo de raciocínio" do Gemma 4 (ignorado
    por servidores que não o conhecem); top_k/top_p seguem a recomendação
    do Gemma e cache_prompt reaproveita o prompt de sistema no llama.cpp."""
    extras = {"chat_template_kwargs": dict(THINKING_OFF), "top_p": 0.95}
    if config.get("local_backend", "managed") == "managed":
        extras.update({"top_k": 64, "cache_prompt": True})
    return extras


# ---------------------------------------------------------------------------
# Download de modelos (com retomada)
# ---------------------------------------------------------------------------
def download_model(model: LocalModel,
                   progress: Optional[Callable[[int, int], None]] = None,
                   is_cancelled: Optional[Callable[[], bool]] = None) -> Path:
    """Baixa o GGUF para MODELS_DIR. Interrompido, continua de onde parou."""
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    final = model.path
    if model.installed:
        return final
    part = final.with_name(final.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    free = shutil.disk_usage(MODELS_DIR).free
    if free < model.size - have + 512 * 1024 ** 2:
        raise ApiError(f"Espaço insuficiente em {MODELS_DIR}: precisa de "
                       f"{human_size(model.size - have)}, há {human_size(free)} livres.")
    headers = {"User-Agent": f"{APP_NAME}/{VERSION} (+{REPO_URL})"}
    if have:
        headers["Range"] = f"bytes={have}-"
    req = urllib.request.Request(model.url, headers=headers)
    try:
        resp = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as exc:
        if exc.code == 416:   # já estava completo
            part.replace(final)
            return final
        raise ApiError(f"Falha ao baixar {model.filename} (HTTP {exc.code})") from None
    except (urllib.error.URLError, OSError) as exc:
        raise ApiError(f"Sem conexão para baixar o modelo: {exc}") from None
    with resp:
        if have and resp.status != 206:   # servidor ignorou o Range: recomeça
            have = 0
        length = int(resp.headers.get("Content-Length") or 0)
        total = have + length if length else model.size
        done = have
        with open(part, "ab" if have else "wb") as fh:
            while True:
                if is_cancelled and is_cancelled():
                    raise Cancelled()
                try:
                    chunk = resp.read(1024 * 1024)
                except (OSError, socket.timeout) as exc:
                    raise ApiError(f"Download interrompido ({exc}); "
                                   "tente de novo para continuar de onde parou.") from None
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    if length and done < total:
        raise ApiError("Download incompleto; tente de novo para continuar.")
    with open(part, "rb") as fh:
        if fh.read(4) != b"GGUF":
            raise ApiError("O arquivo baixado não é um modelo GGUF válido.")
    part.replace(final)
    return final


def installed_files() -> List[Path]:
    try:
        return sorted(p for p in MODELS_DIR.glob("*.gguf") if p.is_file())
    except OSError:
        return []


# ---------------------------------------------------------------------------
# Diagnóstico ("Verificar este computador" e --ia-local)
# ---------------------------------------------------------------------------
def detect_ollama(timeout: float = 1.5) -> Optional[List[str]]:
    try:
        _status, data = _get_json("http://127.0.0.1:11434/api/tags", timeout)
    except (urllib.error.URLError, OSError, ValueError):
        return None
    models = data.get("models", []) if isinstance(data, dict) else []
    return [str(m.get("name")) for m in models if isinstance(m, dict) and m.get("name")]


def diagnose(config) -> str:
    """Relatório em texto: hardware, programas, planos e a linha de comando."""
    hw = detect_hardware(refresh=True)
    lines = ["== Hardware =="]
    if hw.gpus:
        for g in hw.gpus:
            free = f", {human_size(g.vram_free)} livres" if g.vram_free is not None else ""
            lines.append(f"GPU: {g.name} ({g.vendor}) · {human_size(g.vram_total)} de VRAM{free}")
    else:
        lines.append("GPU: nenhuma GPU NVIDIA/AMD com VRAM dedicada encontrada")
    lines.append(f"RAM: {human_size(hw.ram_total)} ({human_size(hw.ram_available)} disponíveis)")
    lines.append(f"CPU: {hw.cpu_cores} núcleos / {hw.cpu_threads} threads")

    lines += ["", "== Programas =="]
    binary = find_llama_server(config.get("local_server_path", ""), refresh=True)
    if binary:
        moe = "sim" if binary.has("--n-cpu-moe") else "não (usa -ot)"
        lines.append(f"llama-server: {binary.display} · --n-cpu-moe: {moe}")
    else:
        text, cmd = llama_install_help()
        lines.append(f"llama-server: não encontrado. {text}\n  {cmd}")
    ollama = detect_ollama()
    if ollama is not None:
        lines.append("Ollama: rodando · modelos: " + (", ".join(ollama) or "nenhum"))

    lines += ["", "== Modelos (estimativa) =="]
    ranked = recommend(hw, int(config.get("local_ctx") or 0))
    best = auto_choice(hw, refresh=True)
    for model, plan in ranked:
        mark = "→ escolha automática" if model.id == best else ""
        state = "baixado" if model.installed else f"download de {human_size(model.size)}"
        lines.append(f"{model.label} [{state}] {mark}")
        lines.append(f"  {plan.verdict_label} · VRAM ~{plan.vram_needed:.1f} GB · "
                     f"RAM ~{plan.ram_needed:.1f} GB · contexto {plan.ctx}")
        lines.append(f"  {plan.speed}")
        if plan.moe and plan.gpu_layers:
            lines.append(f"  --n-cpu-moe {plan.cpu_moe}")
        for note in plan.notes:
            lines.append(f"  • {note}")

    plan = plan_from_config(config, hw)
    lines += ["", "== Comando que o app usará =="]
    fake = binary or ServerBinary("llama-server")
    threads = hw.cpu_cores
    lines.append(shlex.join(plan.args(fake, int(config.get("local_port") or DEFAULT_PORT),
                                      threads, config.get("local_extra_args", ""))))
    return "\n".join(lines)
