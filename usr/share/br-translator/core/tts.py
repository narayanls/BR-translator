# -*- coding: utf-8 -*-
"""
Leitura em voz alta (texto para fala) local com o Piper.

Nada sai do computador: o Piper gera o áudio a partir de uma voz (.onnx +
.onnx.json) instalada localmente. Este módulo não depende de GTK.

    find_piper()        acha o programa do Piper (piper, piper-tts ou python -m piper)
    find_player()       acha um tocador de áudio cru (paplay, pw-cat, aplay, ffplay)
    list_voices()       vozes instaladas (pasta do app, ~/.local/share/piper…,
                        /usr/share/piper-voices e uma pasta extra opcional)
    choose_voice()      melhor voz para um idioma do app (pt-BR, en…)
    Speaker             uma leitura por vez: piper (texto -> PCM) | tocador
    fetch_voice_index() / pick_download() / download_voice()
                        baixa vozes do repositório oficial (rhasspy/piper-voices)
    guess_language()    palpite simples do idioma quando a origem é "Detectar"

O Piper é chamado com --output-raw: o áudio sai em PCM 16 bits mono, frase a
frase, e vai direto para o tocador. Assim a leitura começa logo, mesmo em
textos longos, e o modelo é carregado uma vez só.

Funciona com as duas linhas do Piper:
- piper1-gpl (pip install piper-tts, AUR piper-tts): comando `piper` ou
  `python3 -m piper`;
- rhasspy/piper (binário C++ antigo, AUR piper-tts-bin): `piper` ou `piper-tts`.

Licença: GPL-3.0-or-later
"""

import atexit
import hashlib
import importlib.util
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import weakref
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .translator import APP_NAME, DATA_DIR, REPO_URL, VERSION

USER_AGENT = f"{APP_NAME}/{VERSION} (+{REPO_URL})"

VOICES_DIR = DATA_DIR / "voices"  # vozes baixadas pelo próprio app
PIPER_VOICES_REPO = "https://huggingface.co/rhasspy/piper-voices"
PIPER_VOICES_BASE = f"{PIPER_VOICES_REPO}/resolve/main/"
VOICES_INDEX_URL = PIPER_VOICES_BASE + "voices.json"
VOICES_INDEX_MAX_AGE = 7 * 24 * 3600
PIPER_HOME = "https://github.com/OHF-Voice/piper1-gpl"
HELP_URL = f"{REPO_URL}#leitura-em-voz-alta"

SPEED_MIN, SPEED_MAX, SPEED_DEFAULT = 0.5, 2.0, 1.0

# Ordem de preferência entre vozes instaladas (a melhor primeiro).
QUALITY_ORDER = ("high", "medium", "low", "x_low")
QUALITY_LABELS = {"x_low": "qualidade muito baixa", "low": "qualidade baixa",
                  "medium": "qualidade média", "high": "qualidade alta"}
# Para baixar: a média tem o melhor equilíbrio entre tamanho, velocidade e som.
DOWNLOAD_QUALITY_ORDER = ("medium", "high", "low", "x_low")

# Idioma do app -> código do Piper (idioma_REGIÃO) mais indicado.
PIPER_REGION = {
    "pt-BR": "pt_BR", "pt-PT": "pt_PT", "en": "en_US", "es": "es_ES", "fr": "fr_FR",
    "de": "de_DE", "it": "it_IT", "ja": "ja_JP", "zh-Hans": "zh_CN", "zh-Hant": "zh_CN",
    "ko": "ko_KR", "ru": "ru_RU", "uk": "uk_UA", "ar": "ar_JO", "he": "he_IL",
    "hi": "hi_IN", "tr": "tr_TR", "nl": "nl_NL", "pl": "pl_PL", "sv": "sv_SE",
    "da": "da_DK", "no": "no_NO", "fi": "fi_FI", "cs": "cs_CZ", "ro": "ro_RO",
    "hu": "hu_HU", "el": "el_GR", "ca": "ca_ES", "gl": "gl_ES", "eu": "eu_ES",
    "id": "id_ID", "vi": "vi_VN", "th": "th_TH", "fa": "fa_IR", "sw": "sw_CD",
}

# Vozes sugeridas para baixar (as demais são escolhidas pela qualidade).
PREFERRED_DOWNLOADS = {
    "pt_BR": ("faber", "cadu", "jeff"),
    "pt_PT": ("tugão",),
    "en_US": ("lessac", "amy", "ryan"),
    "en_GB": ("alan", "cori"),
    "es_ES": ("davefx", "sharvard"),
    "es_MX": ("claude", "ald"),
    "fr_FR": ("siwis", "upmc", "tom"),
    "de_DE": ("thorsten", "kerstin"),
    "it_IT": ("paola", "riccardo"),
}
# Usadas se a lista oficial (voices.json) não puder ser baixada.
FALLBACK_DOWNLOADS = {
    "pt_BR": "pt_BR-faber-medium", "pt_PT": "pt_PT-tugão-medium",
    "en_US": "en_US-lessac-medium", "es_ES": "es_ES-davefx-medium",
    "fr_FR": "fr_FR-siwis-medium", "de_DE": "de_DE-thorsten-medium",
    "it_IT": "it_IT-paola-medium",
}

VOICE_ID_RE = re.compile(r"^(?P<code>[A-Za-z]{2,3}[_-][A-Za-z0-9]+)-(?P<name>.+)-(?P<quality>x_low|low|medium|high)$")
MIN_MODEL_BYTES = 1_000_000  # menor que isso é um ponteiro do git-lfs, não um modelo


class TtsError(Exception):
    """Falha na leitura em voz alta, com mensagem pronta para o usuário."""

    def __init__(self, message: str, kind: str = "error"):
        super().__init__(message)
        self.kind = kind  # "piper", "player", "voice", "download" ou "error"


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------------------
# Idiomas
# ---------------------------------------------------------------------------
def piper_code(lang: str) -> str:
    """pt-BR -> pt_BR, en -> en_US, zh-Hans -> zh_CN…"""
    return PIPER_REGION.get(lang) or (lang or "").replace("-", "_")


def lang_family(code: str) -> str:
    """pt_BR, pt-PT, pt -> pt."""
    return re.split(r"[-_]", code or "", maxsplit=1)[0].lower()


_STOPWORDS = {
    "pt": "não que de um uma é com para os as do da em você está são também mas isso "
          "muito pelo pela nos ao foi ser tem seu sua".split(),
    "en": "the and is are you of to in that it with for this was be have not on "
          "what but they will would".split(),
    "es": "el la los las que de y es en un una por con para está pero muy del al "
          "se lo como más".split(),
    "fr": "le la les et est un une des du que pour pas vous je dans ce il elle "
          "sur avec au qui".split(),
    "de": "der die das und ist nicht ich sie ein eine zu mit auf den dem es wir "
          "auch sich von".split(),
    "it": "il lo la gli che di e è un una per non sono con del della le si mi ma "
          "anche questo".split(),
}


def guess_language(text: str, fallback: str = "pt-BR") -> str:
    """Palpite simples do idioma (para "Detectar idioma" antes de traduzir).

    Usa a escrita (cirílico, árabe, CJK…) e palavras muito comuns das línguas
    latinas mais usadas. Quando não dá para saber, devolve `fallback`."""
    sample = (text or "")[:3000]
    if not sample.strip():
        return fallback

    def count(pattern):
        return len(re.findall(pattern, sample))

    letters = max(1, count(r"\w"))
    scripts = [
        ("ja", r"[぀-ヿ]"), ("ko", r"[가-힯ᄀ-ᇿ]"),
        ("zh-Hans", r"[一-鿿]"), ("ru", r"[Ѐ-ӿ]"),
        ("ar", r"[؀-ۿ]"), ("he", r"[֐-׿]"),
        ("hi", r"[ऀ-ॿ]"), ("th", r"[฀-๿]"),
        ("el", r"[Ͱ-Ͽ]"),
    ]
    for lang, pattern in scripts:
        if count(pattern) / letters > 0.2:
            if lang == "zh-Hans" and count(r"[぀-ヿ]"):
                return "ja"
            if lang == "ru" and count(r"[їєіґЇЄІҐ]"):
                return "uk"
            if lang == "ar" and count(r"[پچژگ]"):
                return "fa"
            return lang

    words = re.findall(r"[^\W\d_]+", sample.lower())
    if not words:
        return fallback
    scores = {lang: sum(1 for w in words if w in stop) for lang, stop in _STOPWORDS.items()}
    scores["pt"] += 2 * count(r"[ãõÃÕ]") + count(r"ç")
    scores["es"] += 2 * count(r"[ñ¿¡]")
    scores["de"] += 2 * count(r"[äöüßÄÖÜ]")
    best = max(scores, key=scores.get)
    if scores[best] == 0:
        return fallback
    if best == "pt":
        return fallback if lang_family(fallback) == "pt" else "pt-BR"
    return best


# ---------------------------------------------------------------------------
# Programa do Piper
# ---------------------------------------------------------------------------
@dataclass
class PiperInfo:
    cmd: list            # comando base (ex.: ["/usr/bin/piper"] ou [python, "-m", "piper"])
    raw_flag: str        # --output-raw ou --output_raw
    length_flag: str     # --length-scale ou --length_scale

    @property
    def display(self) -> str:
        return " ".join(self.cmd)


_piper_lock = threading.Lock()
_piper_cache: dict = {}   # caminho pedido -> (PiperInfo | None, quando)
_NEGATIVE_TTL = 15.0      # "não encontrado" é revisto depois disso (o usuário pode instalar)


def _probe_piper(cmd: list) -> Optional[PiperInfo]:
    """Confere se `cmd` é o Piper TTS (e não o configurador de mouses "piper"
    do libratbag, que tem o mesmo nome) e descobre a grafia das opções."""
    env = dict(os.environ)
    env.pop("DISPLAY", None)          # o piper do libratbag é um app GTK:
    env.pop("WAYLAND_DISPLAY", None)  # sem tela ele nunca abre janela
    try:
        proc = subprocess.run(cmd + ["--help"], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=30, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    out = (proc.stdout + proc.stderr).decode("utf-8", "replace")
    if "--model" not in out:
        return None
    raw = "--output-raw" if "--output-raw" in out else "--output_raw"
    length = "--length-scale" if "--length-scale" in out else "--length_scale"
    return PiperInfo(cmd=list(cmd), raw_flag=raw, length_flag=length)


def _piper_candidates(custom: str):
    if custom:
        path = os.path.expanduser(custom.strip())
        found = shutil.which(path) or (path if os.path.isfile(path) else None)
        if found:
            yield [found]
        return
    seen = set()
    home = Path.home()
    for name in ("piper-tts", "piper"):
        found = shutil.which(name)
        if found:
            seen.add(os.path.realpath(found))
            yield [found]
    for path in ("/usr/lib/piper/piper", "/usr/lib/piper-tts/piper", "/opt/piper/piper",
                 "/opt/piper-tts/piper", str(home / ".local/bin/piper"),
                 str(home / ".local/share/piper/piper"), str(home / ".local/opt/piper/piper")):
        if os.path.isfile(path) and os.access(path, os.X_OK) \
                and os.path.realpath(path) not in seen:
            yield [path]
    try:
        has_module = importlib.util.find_spec("piper") is not None
    except (ImportError, ValueError):
        has_module = False
    if has_module:
        yield [sys.executable, "-m", "piper"]


def find_piper(custom: str = "", refresh: bool = False) -> Optional[PiperInfo]:
    """Acha o Piper (pode demorar alguns segundos na primeira vez: rode fora
    da thread da interface). O resultado fica guardado."""
    key = (custom or "").strip()
    with _piper_lock:
        cached = _piper_cache.get(key)
        if cached and not refresh:
            info, when = cached
            if info is not None or time.monotonic() - when < _NEGATIVE_TTL:
                return info
        info = None
        for cmd in _piper_candidates(key):
            info = _probe_piper(cmd)
            if info:
                break
        _piper_cache[key] = (info, time.monotonic())
        return info


# ---------------------------------------------------------------------------
# Tocador de áudio
# ---------------------------------------------------------------------------
_pwcat_raw = None


def _pwcat_supports_raw(path: str) -> bool:
    global _pwcat_raw
    if _pwcat_raw is None:
        try:
            out = subprocess.run([path, "--help"], capture_output=True, timeout=5)
            _pwcat_raw = b"--raw" in (out.stdout + out.stderr)
        except (OSError, subprocess.SubprocessError):
            _pwcat_raw = False
    return _pwcat_raw


def find_player(rate: int) -> Optional[list]:
    """Comando que toca PCM s16le mono lido da entrada padrão."""
    rate = int(rate or 22050)
    path = shutil.which("paplay")  # PulseAudio e PipeWire (pipewire-pulse)
    if path:
        return [path, "--raw", f"--rate={rate}", "--channels=1", "--format=s16le",
                f"--client-name={APP_NAME}", "--stream-name=Leitura em voz alta"]
    path = shutil.which("pw-cat")  # PipeWire puro
    if path and _pwcat_supports_raw(path):
        return [path, "--playback", "--raw", "--rate", str(rate), "--channels", "1",
                "--format", "s16", "-"]
    path = shutil.which("aplay")  # ALSA (alsa-utils)
    if path:
        return [path, "-q", "-t", "raw", "-f", "S16_LE", "-r", str(rate), "-c", "1", "-"]
    path = shutil.which("ffplay")  # FFmpeg
    if path:
        return [path, "-nodisp", "-autoexit", "-loglevel", "error", "-f", "s16le",
                "-ar", str(rate), "-ch_layout", "mono", "-i", "-"]
    return None


# ---------------------------------------------------------------------------
# Vozes instaladas
# ---------------------------------------------------------------------------
@dataclass
class Voice:
    id: str              # nome do arquivo sem .onnx (ex.: pt_BR-faber-medium)
    model: Path
    config: Path
    code: str            # pt_BR
    name: str            # faber
    quality: str         # medium
    sample_rate: int = 22050
    num_speakers: int = 1
    language: str = ""   # nome do idioma (do arquivo da voz)

    @property
    def family(self) -> str:
        return lang_family(self.code)

    @property
    def label(self) -> str:
        quality = QUALITY_LABELS.get(self.quality, self.quality)
        return f"{self.name.replace('_', ' ').title()} · {quality}"

    def rank(self) -> tuple:
        q = QUALITY_ORDER.index(self.quality) if self.quality in QUALITY_ORDER else 9
        return (q, self.num_speakers > 1, self.id)


def voice_dirs(extra: str = "") -> list:
    """Pastas onde procurar vozes, da mais específica para a mais geral."""
    share = DATA_DIR.parent  # ~/.local/share
    dirs = []
    if extra and extra.strip():
        dirs.append(Path(os.path.expanduser(extra.strip())))
    dirs += [
        VOICES_DIR,
        share / "piper" / "voices", share / "piper-voices", share / "piper",
        share / "piper-tts",
        Path("/usr/local/share/piper-voices"), Path("/usr/share/piper-voices"),
        Path("/usr/share/piper/voices"), Path("/usr/share/piper-tts"),
        Path("/usr/lib/piper"), Path("/opt/piper/voices"),
    ]
    return dirs


def _load_voice(model: Path) -> Optional[Voice]:
    config = model.with_name(model.name + ".json")
    if not config.is_file():
        return None
    try:
        if model.stat().st_size < MIN_MODEL_BYTES:
            return None
        with open(config, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    vid = model.name[:-len(".onnx")]
    match = VOICE_ID_RE.match(vid)
    lang = data.get("language") if isinstance(data.get("language"), dict) else {}
    audio = data.get("audio") if isinstance(data.get("audio"), dict) else {}
    code = str(lang.get("code") or (match.group("code") if match else "")).replace("-", "_")
    if not code:
        espeak = data.get("espeak") if isinstance(data.get("espeak"), dict) else {}
        code = str(espeak.get("voice") or "").replace("-", "_")
    if not code:
        return None
    lang_part, _sep, region = code.partition("_")
    code = lang_part.lower() + (f"_{region.upper()}" if region else "")
    name = str(data.get("dataset") or (match.group("name") if match else vid))
    quality = str(audio.get("quality") or (match.group("quality") if match else ""))
    try:
        rate = int(audio.get("sample_rate") or 22050)
        speakers = int(data.get("num_speakers") or 1)
    except (TypeError, ValueError):
        rate, speakers = 22050, 1
    language = str(lang.get("name_native") or lang.get("name_english") or "")
    return Voice(id=vid, model=model, config=config, code=code, name=name, quality=quality,
                 sample_rate=rate, num_speakers=speakers, language=language)


_voices_cache = {"key": None, "when": 0.0, "voices": []}
_VOICES_TTL = 20.0


def invalidate_voices() -> None:
    _voices_cache["key"] = None


def list_voices(extra_dir: str = "", refresh: bool = False) -> list:
    """Vozes instaladas (sem repetir a mesma voz em pastas diferentes)."""
    key = (extra_dir or "").strip()
    now = time.monotonic()
    if not refresh and _voices_cache["key"] == key and now - _voices_cache["when"] < _VOICES_TTL:
        return list(_voices_cache["voices"])
    voices, seen_files, seen_ids = [], set(), set()
    for base in voice_dirs(key):
        if not base.is_dir():
            continue
        base_depth = len(base.parts)
        for root, dirs, files in os.walk(base, followlinks=True):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d != "espeak-ng-data"
                       and len(Path(root).parts) - base_depth < 6]
            for fname in files:
                if not fname.endswith(".onnx"):
                    continue
                path = Path(root) / fname
                real = os.path.realpath(path)
                if real in seen_files:
                    continue
                seen_files.add(real)
                voice = _load_voice(path)
                if voice and voice.id not in seen_ids:
                    seen_ids.add(voice.id)
                    voices.append(voice)
    voices.sort(key=lambda v: (v.code, v.rank()))
    _voices_cache.update(key=key, when=now, voices=voices)
    return list(voices)


def voices_for(voices: list, lang: str) -> list:
    """Vozes que servem para o idioma: primeiro as da mesma região
    (pt_BR para pt-BR), depois as do mesmo idioma (pt_PT para pt-BR)."""
    code = piper_code(lang).casefold()
    family = lang_family(lang)
    exact = [v for v in voices if v.code.casefold() == code]
    near = [v for v in voices if v.family == family and v.code.casefold() != code]
    return sorted(exact, key=Voice.rank) + sorted(near, key=Voice.rank)


def choose_voice(voices: list, lang: str, preferred: Optional[dict] = None) -> Optional[Voice]:
    """Melhor voz para o idioma, respeitando a escolha do usuário
    (preferred: código do Piper -> id da voz, ex.: {"pt_BR": "pt_BR-faber-medium"})."""
    options = voices_for(voices, lang)
    if not options:
        return None
    best_code = options[0].code
    want = (preferred or {}).get(best_code) if isinstance(preferred, dict) else None
    for v in options:
        if want and v.id == want and v.code == best_code:
            return v
    return options[0]


# ---------------------------------------------------------------------------
# Leitura
# ---------------------------------------------------------------------------
_MD_PATTERNS = [
    (re.compile(r"^\s{0,3}#{1,6}\s+", re.M), ""),       # títulos
    (re.compile(r"^\s{0,3}>\s?", re.M), ""),            # citações
    (re.compile(r"^\s*[-*+•]\s+", re.M), ""),           # listas
    (re.compile(r"(\*\*|__|`+|~~)"), ""),               # ênfase e código
    (re.compile(r"!?\[([^\]]+)\]\([^)]+\)"), r"\1"),    # links: lê só o texto
]


def prepare_text(text: str) -> str:
    """Texto para o Piper: uma linha por parágrafo, sem marcações de Markdown."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    for pattern, repl in _MD_PATTERNS:
        text = pattern.sub(repl, text)
    lines = [" ".join(line.split()) for line in text.split("\n")]
    return "\n".join(line for line in lines if line) + "\n"


def _tail(dq) -> str:
    lines = [ln for ln in dq if ln.strip()]
    errors = [ln for ln in lines if re.search(r"error|erro|exception|fail", ln, re.I)]
    return (errors or lines)[-1].strip() if lines else ""


@dataclass
class _Job:
    id: int
    text: str
    voice: Voice
    speed: float
    piper_path: str
    on_finished: Optional[Callable]
    cancelled: threading.Event = field(default_factory=threading.Event)
    procs: list = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def cancel(self):
        self.cancelled.set()
        with self.lock:
            procs = list(self.procs)
        for proc in procs:
            if proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass


_speakers: "weakref.WeakSet[Speaker]" = weakref.WeakSet()


@atexit.register
def _stop_all():
    """Ao sair do app, nada continua falando em segundo plano."""
    for speaker in list(_speakers):
        speaker.stop()


class Speaker:
    """Lê um texto por vez: o Piper gera o áudio e o tocador reproduz.

    speak() volta na hora; o trabalho acontece numa thread. on_finished(job_id,
    erro) é chamado dessa thread ao terminar (erro é None se acabou bem ou foi
    interrompido): quem usa GTK deve repassar com GLib.idle_add."""

    _ids = itertools.count(1)

    def __init__(self):
        self._lock = threading.Lock()
        self._job: Optional[_Job] = None
        _speakers.add(self)

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._job is not None

    def speak(self, text: str, voice: Voice, speed: float = SPEED_DEFAULT,
              piper_path: str = "", on_finished: Optional[Callable] = None) -> int:
        self.stop()
        try:
            speed = min(SPEED_MAX, max(SPEED_MIN, float(speed)))
        except (TypeError, ValueError):
            speed = SPEED_DEFAULT
        job = _Job(id=next(self._ids), text=prepare_text(text), voice=voice, speed=speed,
                   piper_path=piper_path, on_finished=on_finished)
        with self._lock:
            self._job = job
        threading.Thread(target=self._run, args=(job,), daemon=True,
                         name=f"tts-{job.id}").start()
        return job.id

    def stop(self) -> None:
        with self._lock:
            job, self._job = self._job, None
        if job:
            job.cancel()

    # -- thread de trabalho ----------------------------------------------------
    def _run(self, job: _Job):
        error = None
        try:
            self._play(job)
        except Cancelled:
            pass
        except TtsError as exc:
            error = exc
        except Exception as exc:  # noqa: BLE001 - nunca deixar a interface esperando
            error = TtsError(f"Erro inesperado na leitura: {exc}")
        finally:
            with self._lock:
                if self._job is job:
                    self._job = None
            if job.cancelled.is_set():
                error = None
            if job.on_finished:
                try:
                    job.on_finished(job.id, error)
                except Exception:  # noqa: BLE001
                    pass

    def _play(self, job: _Job):
        if not job.text.strip():
            return
        piper = find_piper(job.piper_path)
        if piper is None:
            where = f" em “{job.piper_path}”" if job.piper_path else ""
            raise TtsError(f"Piper não encontrado{where}. Instale o piper-tts para ouvir os textos.",
                           kind="piper")
        player = find_player(job.voice.sample_rate)
        if player is None:
            raise TtsError("Nenhum tocador de áudio encontrado: instale pulseaudio-utils "
                           "(paplay), pipewire ou alsa-utils (aplay).", kind="player")
        if job.cancelled.is_set():
            raise Cancelled()

        cmd = piper.cmd + ["-m", str(job.voice.model), "-c", str(job.voice.config),
                           piper.raw_flag, piper.length_flag, f"{1.0 / job.speed:.3f}"]
        try:
            synth = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE)
        except OSError as exc:
            raise TtsError(f"Não foi possível iniciar o Piper: {exc}", kind="piper") from exc
        try:
            play = subprocess.Popen(player, stdin=synth.stdout, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE)
        except OSError as exc:
            synth.kill()
            synth.wait()
            raise TtsError(f"Não foi possível iniciar o tocador ({player[0]}): {exc}",
                           kind="player") from exc
        synth.stdout.close()  # agora é do tocador; se ele fechar, o Piper para

        with job.lock:
            job.procs = [synth, play]
        if job.cancelled.is_set():
            job.cancel()

        synth_err, play_err = deque(maxlen=40), deque(maxlen=20)
        readers = [threading.Thread(target=self._drain, args=(p.stderr, dq), daemon=True)
                   for p, dq in ((synth, synth_err), (play, play_err))]
        for t in readers:
            t.start()

        try:
            synth.stdin.write(job.text.encode("utf-8"))
            synth.stdin.close()
        except (BrokenPipeError, OSError, ValueError):
            pass  # o Piper morreu ou a leitura foi interrompida: o erro vem abaixo

        play.wait()
        try:
            synth.wait(timeout=3)
        except subprocess.TimeoutExpired:
            synth.kill()
            synth.wait()
        for t in readers:
            t.join(timeout=1)

        if job.cancelled.is_set():
            raise Cancelled()
        if synth.returncode not in (0, None) and synth.returncode != -13:  # -13: SIGPIPE
            detail = _tail(synth_err)
            raise TtsError("O Piper não conseguiu gerar o áudio"
                           + (f": {detail}" if detail else f" (código {synth.returncode})."),
                           kind="piper")
        if play.returncode not in (0, None):
            detail = _tail(play_err)
            raise TtsError(f"O tocador {os.path.basename(player[0])} falhou"
                           + (f": {detail}" if detail else f" (código {play.returncode})."),
                           kind="player")

    @staticmethod
    def _drain(stream, dq):
        try:
            for raw in iter(stream.readline, b""):
                dq.append(raw.decode("utf-8", "replace").rstrip())
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Download de vozes (repositório oficial do Piper no Hugging Face)
# ---------------------------------------------------------------------------
def _urlopen(url: str, timeout: float = 30):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(req, timeout=timeout)


def _file_url(path: str) -> str:
    return PIPER_VOICES_BASE + urllib.parse.quote(path, safe="/") + "?download=true"


def fetch_voice_index(timeout: float = 20) -> dict:
    """Lista oficial de vozes (voices.json), guardada por 7 dias em VOICES_DIR."""
    cache = VOICES_DIR / "voices.json"
    try:
        fresh = time.time() - cache.stat().st_mtime < VOICES_INDEX_MAX_AGE
    except OSError:
        fresh = False
    if not fresh:
        try:
            with _urlopen(VOICES_INDEX_URL, timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, dict) and data:
                VOICES_DIR.mkdir(parents=True, exist_ok=True)
                tmp = cache.with_suffix(".tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, cache)
                return data
        except (OSError, ValueError, urllib.error.URLError):
            pass  # sem internet: usa a cópia antiga, se houver
    try:
        data = json.loads(cache.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _entry_from_id(voice_id: str) -> Optional[dict]:
    """Monta a entrada de uma voz sem a lista oficial (caminho padrão do repositório)."""
    m = VOICE_ID_RE.match(voice_id)
    if not m:
        return None
    code, name, quality = m.group("code"), m.group("name"), m.group("quality")
    base = f"{lang_family(code)}/{code}/{name}/{quality}/{voice_id}"
    return {"key": voice_id, "name": name, "quality": quality, "num_speakers": 1,
            "language": {"code": code, "family": lang_family(code)},
            "files": {f"{base}.onnx": {}, f"{base}.onnx.json": {}}}


def pick_download(index: dict, lang: str) -> Optional[dict]:
    """Voz recomendada para baixar para o idioma do app."""
    code = piper_code(lang)
    family = lang_family(lang)
    entries = [e for e in (index or {}).values() if isinstance(e, dict) and e.get("files")]

    def ecode(e):
        return str((e.get("language") or {}).get("code") or "")

    exact = [e for e in entries if ecode(e).casefold() == code.casefold()]
    candidates = exact or [e for e in entries if lang_family(ecode(e)) == family]
    if candidates:
        def rank(e):
            names = PREFERRED_DOWNLOADS.get(ecode(e), ())
            name = str(e.get("name") or "")
            q = str(e.get("quality") or "")
            return (names.index(name) if name in names else len(names),
                    DOWNLOAD_QUALITY_ORDER.index(q) if q in DOWNLOAD_QUALITY_ORDER else 9,
                    int(e.get("num_speakers") or 1) > 1,
                    ecode(e) != PIPER_REGION.get(lang, code),
                    str(e.get("key") or ""))
        return min(candidates, key=rank)
    fallback = FALLBACK_DOWNLOADS.get(code)
    return _entry_from_id(fallback) if fallback else None


def download_size(entry: dict) -> int:
    return sum(int((info or {}).get("size_bytes") or 0)
               for path, info in (entry.get("files") or {}).items()
               if path.endswith((".onnx", ".onnx.json")))


def download_voice(entry: dict, dest: Path = VOICES_DIR,
                   progress: Optional[Callable] = None,
                   is_cancelled: Optional[Callable] = None) -> Path:
    """Baixa o .onnx e o .onnx.json de uma voz para `dest` e devolve o .onnx.

    progress(baixado, total) é chamado da thread do download (total pode ser 0
    se o tamanho não for conhecido)."""
    files = [(p, info or {}) for p, info in (entry.get("files") or {}).items()
             if p.endswith((".onnx", ".onnx.json"))]
    files.sort(key=lambda item: item[0].endswith(".onnx"))  # .json primeiro (pequeno)
    if len(files) != 2:
        raise TtsError("A voz escolhida não tem os arquivos esperados.", kind="download")
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    total = download_size(entry)
    done = 0
    result = None
    for path, info in files:
        target = dest / os.path.basename(path)
        tmp = target.with_name(f".{target.name}.part")
        md5 = hashlib.md5()
        try:
            with _urlopen(_file_url(path), timeout=60) as resp, open(tmp, "wb") as out:
                if not total:
                    try:
                        total_this = int(resp.headers.get("Content-Length") or 0)
                    except ValueError:
                        total_this = 0
                else:
                    total_this = 0
                while True:
                    if is_cancelled and is_cancelled():
                        raise Cancelled()
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    md5.update(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total or total_this)
            expected = info.get("md5_digest")
            if expected and md5.hexdigest() != expected:
                raise TtsError(f"O arquivo {target.name} chegou corrompido. Tente de novo.",
                               kind="download")
            size = info.get("size_bytes")
            if size and tmp.stat().st_size != int(size):
                raise TtsError(f"O download de {target.name} ficou incompleto. Tente de novo.",
                               kind="download")
            os.replace(tmp, target)
        except urllib.error.HTTPError as exc:
            raise TtsError(f"Não foi possível baixar {target.name} (HTTP {exc.code}).",
                           kind="download") from exc
        except urllib.error.URLError as exc:
            raise TtsError(f"Sem conexão com o repositório de vozes: {exc.reason}",
                           kind="download") from exc
        except OSError as exc:
            raise TtsError(f"Erro ao salvar {target.name}: {exc}", kind="download") from exc
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
        if target.name.endswith(".onnx"):
            result = target
    invalidate_voices()
    return result
