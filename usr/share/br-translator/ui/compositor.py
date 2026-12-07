# -*- coding: utf-8 -*-
"""Ajustes que dependem do compositor (hoje: Niri).

Por que a transparência fica cinza no Niri
------------------------------------------
O Niri desenha o *focus ring* e a borda como um retângulo SÓLIDO atrás das
janelas que usam decoração do lado do cliente (CSD), porque elas podem ter
qualquer formato. Toda janela libadwaita usa CSD (mesmo com `prefer-no-csd`),
então, quando o fundo do app fica translúcido, o que aparece por trás é esse
retângulo (cinza/cor do tema) e não o papel de parede. No Umbriel isso não
acontece, por isso lá funciona.

O app não consegue mudar isso pelo protocolo Wayland. A correção é uma regra
de janela no Niri:

    window-rule {
        match app-id=r#"^io\\.github\\.narayanls\\.br-translator$"#
        draw-border-with-background false
    }

Com ela o Niri desenha o focus ring/borda EM VOLTA da janela, sem fundo.
Este módulo detecta o Niri, verifica se a regra já existe (inclusive em
arquivos com `include`) e, só quando o usuário pede, acrescenta a regra.
Em configurações divididas com `include` (como a do CachyOS, com
cfg/rules.kdl) ela vai para o arquivo de regras; senão, para o fim do
config.kdl. Antes de gravar valida com `niri validate` e guarda um backup.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import core

RULE_MARKER = "BR-translator: fundo translúcido"

NIRI_RULE = (
    f"// {RULE_MARKER} sem o retângulo do focus ring/borda por trás\n"
    "// (adicionado pelo app; pode apagar este bloco quando quiser)\n"
    "window-rule {\n"
    f'    match app-id=r#"^{core.APP_ID.replace(".", chr(92) + ".")}$"#\n'
    "    draw-border-with-background false\n"
    "}\n"
)

# Estados de niri_rule_state()
APPLIED = "applied"       # a regra (ou uma global equivalente) já existe
MISSING = "missing"       # config encontrado, regra ausente
NO_CONFIG = "no-config"   # não achei/não consegui ler o config.kdl


# -- detecção -------------------------------------------------------------------
def is_niri() -> bool:
    if os.environ.get("NIRI_SOCKET"):
        return True
    desktops = os.environ.get("XDG_CURRENT_DESKTOP", "") + ":" + \
        os.environ.get("XDG_SESSION_DESKTOP", "")
    return any(d.strip().lower() == "niri" for d in desktops.split(":"))


def niri_config_path() -> Path:
    """Mesmo caminho que o Niri usa: $NIRI_CONFIG ou ~/.config/niri/config.kdl."""
    env = os.environ.get("NIRI_CONFIG")
    if env:
        return Path(env).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / "niri" / "config.kdl"


# -- leitura do KDL (o suficiente para achar a regra) ----------------------------
_STRING = r'r(#*)".*?"\1|"(?:\\.|[^"\\])*"'


def _strip_comments(text: str) -> str:
    """Remove comentários // e /* */ sem estragar strings (inclusive r#"…"#)."""
    out, i, n = [], 0, len(text)
    string_re = re.compile(_STRING, re.S)
    while i < n:
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            depth, i = 1, i + 2
            while i < n and depth:
                if text.startswith("/*", i):
                    depth, i = depth + 1, i + 2
                elif text.startswith("*/", i):
                    depth, i = depth - 1, i + 2
                else:
                    if text[i] == "\n":
                        out.append("\n")  # mantém a numeração das linhas
                    i += 1
        else:
            m = string_re.match(text, i)
            if m:
                out.append(m.group(0))
                i = m.end()
            else:
                out.append(text[i])
                i += 1
    return "".join(out)


def _window_rule_blocks(text: str):
    """Conteúdo de cada `window-rule { … }` ativo (ignora os com /- antes)."""
    string_re = re.compile(_STRING, re.S)
    for m in re.finditer(r"(/-\s*)?\bwindow-rule\s*\{", text):
        if m.group(1):
            continue
        depth, i, start = 1, m.end(), m.end()
        while i < len(text) and depth:
            s = string_re.match(text, i)
            if s:
                i = s.end()
                continue
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
            i += 1
        yield text[start:i - 1]


def _rule_covers_app(block: str) -> bool:
    if not re.search(r"(?<!/-)\bdraw-border-with-background\s+(false|#false)\b", block):
        return False
    matches = re.findall(r"^\s*match\b(.*)$", block, re.M)
    if not matches:
        return True  # regra global: vale para todas as janelas
    app = core.APP_ID.lower()
    for line in matches:
        if "br-translator" in line.lower() or app in line.lower().replace("\\", ""):
            return True
    return False


_INCLUDE_RE = re.compile(r'(?<!/-)\binclude\s+"([^"]+)"')


def _include_path(base_dir: Path, literal: str) -> Path:
    inc = Path(os.path.expanduser(literal))
    return inc if inc.is_absolute() else base_dir / inc


def _config_files(path: Path, seen=None):
    """O config.kdl e os arquivos de `include "…"` (Niri >= 25.11)."""
    seen = set() if seen is None else seen
    try:
        real = path.resolve()
    except OSError:
        return
    if real in seen:
        return
    seen.add(real)
    try:
        text = real.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return
    clean = _strip_comments(text)
    yield real, clean
    for literal in _INCLUDE_RE.findall(clean):
        yield from _config_files(_include_path(path.parent, literal), seen)


def niri_rule_state() -> str:
    path = niri_config_path()
    found = False
    for _file, clean in _config_files(path):
        found = True
        if any(_rule_covers_app(b) for b in _window_rule_blocks(clean)):
            return APPLIED
    return MISSING if found else NO_CONFIG


# Chaves do config do Niri que mudam o que aparece atrás de uma janela.
_INTERESTING = re.compile(
    r"\b(prefer-no-csd|focus-ring|border|draw-border-with-background|"
    r"background-color|background-effect|blur|xray|opacity|"
    r"active-color|inactive-color|geometry-corner-radius|clip-to-geometry)\b")
_KEEP_IN = ("focus-ring", "border", "background-effect", "blur", "shadow")


def describe_niri_config() -> dict:
    """Resumo para o modo --debug: arquivos lidos, regras que cobrem o app e
    linhas que afetam fundo, borda, focus ring, blur e opacidade."""
    path = niri_config_path()
    info = {"path": str(path), "files": [], "rules": [], "lines": [],
            "state": niri_rule_state()}
    target, _literal, why = niri_rule_target()
    info["target"] = f"{target} — {why}"
    for file, clean in _config_files(path):
        info["files"].append(str(file))
        for block in _window_rule_blocks(clean):
            if _rule_covers_app(block):
                info["rules"].append((file.name, " ".join(block.split())[:160]))
        stack = []  # blocos abertos, para mostrar "layout > focus-ring: off"
        for no, line in enumerate(clean.splitlines(), 1):
            s = line.strip()
            ctx = " > ".join(stack)
            words = re.findall(r"[\w-]+", s.split("{")[0])
            interesting = s and not s.startswith("/-") and (
                _INTERESTING.search(s)
                or (stack and stack[-1] in _KEEP_IN and words[:1] in (["on"], ["off"])))
            if interesting:
                where = f"{file.name}:{no}" + (f" [{ctx}]" if ctx else "")
                info["lines"].append((where, s[:160]))
            for ch in s:
                if ch == "{":
                    stack.append(words[0] if words else "?")
                elif ch == "}" and stack:
                    stack.pop()
    return info


def needs_niri_fix() -> bool:
    return is_niri() and niri_rule_state() != APPLIED


# -- onde gravar ----------------------------------------------------------------
def niri_rule_target():
    """Escolhe o arquivo que recebe a regra. Retorna (arquivo, include, motivo).

    Configurações divididas com `include` (padrão do CachyOS: cfg/rules.kdl,
    cfg/layout.kdl…) recebem a regra no arquivo de regras, e não no fim do
    config.kdl. `include` é o texto do include no config.kdl (None quando o
    destino é o próprio config.kdl). Só olha os includes diretos do
    config.kdl, que é como essas configurações costumam ser organizadas."""
    main = niri_config_path()
    try:
        clean = _strip_comments(main.resolve().read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return main, None, "config.kdl"
    candidates = []
    for literal in dict.fromkeys(_INCLUDE_RE.findall(clean)):  # sem repetidos
        path = _include_path(main.parent, literal)
        try:
            inc_clean = _strip_comments(path.resolve().read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        rules = sum(1 for _b in _window_rule_blocks(inc_clean))
        named = "rule" in path.stem.lower()
        candidates.append((named, rules, path, literal))

    named = [c for c in candidates if c[0]]
    if named:
        _n, rules, path, literal = max(named, key=lambda c: c[1])
        return path, literal, f"arquivo de regras incluído pelo config.kdl ({rules} window-rule)"
    with_rules = [c for c in candidates if c[1] > 0]
    if with_rules:
        _n, rules, path, literal = max(with_rules, key=lambda c: c[1])
        return path, literal, f"arquivo incluído com mais window-rule ({rules})"
    return main, None, "config.kdl (sem arquivo de regras separado)"


# -- correção -------------------------------------------------------------------
TMP_SUFFIX = ".br-translator.tmp"


def apply_niri_rule():
    """Acrescenta a regra à configuração do Niri. Retorna (ok, mensagem).

    Roda comandos externos (niri validate): chame fora da thread da interface."""
    ok, msg = _apply_niri_rule()
    _log(f"Corrigir no Niri → {'ok' if ok else 'falhou'}: {msg}")
    if ok:
        _log(f"Estado da regra depois de gravar: {niri_rule_state()}")
    return ok, msg


def _log(msg):
    from .debug import log  # import tardio: este módulo não depende do GTK
    log(msg)


def _writable(path: Path) -> bool:
    return os.access(path, os.W_OK) and os.access(path.parent, os.W_OK)


def _validate(niri, config: Path):
    """Roda `niri validate`. Retorna (ok, detalhe). Sem o niri, não bloqueia."""
    if not niri:
        return True, ""
    try:
        res = subprocess.run([niri, "validate", "-c", str(config)],
                             capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        _log(f"niri validate não rodou: {exc}")
        return True, ""
    out = (res.stderr or res.stdout or "").strip()
    _log(f"niri validate → código {res.returncode}: {out[-400:]}")
    if res.returncode == 0:
        return True, ""
    lines = out.splitlines()
    return False, lines[-1] if lines else f"código {res.returncode}"


def _write_like(path: Path, text: str, model: Path) -> None:
    path.write_text(text, encoding="utf-8")
    shutil.copymode(model, path)


def _apply_niri_rule():
    main = niri_config_path()
    state = niri_rule_state()
    if state == APPLIED:
        return True, "A regra já está na configuração do Niri."
    if state == NO_CONFIG:
        return False, (f"Não encontrei {main}. Copie a regra e cole na sua "
                       "configuração do Niri.")

    target, literal, why = niri_rule_target()
    main_real, target_real = main.resolve(), target.resolve()  # podem ser links
    _log(f"Corrigir no Niri: config {main} (real: {main_real})")
    _log(f"Destino da regra: {target_real} — {why}")

    readonly = [p for p in {main_real, target_real} if not _writable(p)]
    if readonly:
        return False, (f"Sem permissão para alterar {readonly[0]} (configuração somente "
                       "leitura, como no NixOS/Home Manager). Copie a regra e "
                       "adicione-a por lá.")
    try:
        main_text = main_real.read_text(encoding="utf-8")
        target_text = main_text if literal is None else target_real.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return False, f"Não foi possível ler a configuração: {exc}"
    new_target = target_text.rstrip("\n") + "\n\n" + NIRI_RULE

    # Validação sem tocar nos arquivos reais: cópias temporárias nas mesmas
    # pastas (includes relativos continuam valendo). Se o destino é um
    # include, a cópia do config.kdl passa a incluir a cópia do arquivo.
    tmp_main = main_real.with_name(main_real.name + TMP_SUFFIX)
    tmp_target = None
    try:
        if literal is None:
            _write_like(tmp_main, new_target, main_real)
        else:
            tmp_target = target.with_name(target.name + TMP_SUFFIX)
            _write_like(tmp_target, new_target, target_real)
            pattern = r'(\binclude\s+")' + re.escape(literal) + r'(")'
            tmp_main_text = re.sub(pattern, lambda m: m.group(1) + literal + TMP_SUFFIX
                                   + m.group(2), main_text)
            _write_like(tmp_main, tmp_main_text, main_real)
    except OSError as exc:
        for tmp in (tmp_main, tmp_target):
            if tmp:
                tmp.unlink(missing_ok=True)
        return False, f"Não foi possível gravar na pasta do Niri: {exc}"

    niri = shutil.which("niri")
    ok, detail = _validate(niri, tmp_main)
    tmp_main.unlink(missing_ok=True)
    if tmp_target:
        tmp_target.unlink(missing_ok=True)
    if not ok:
        return False, ("O Niri recusou a configuração (nada foi alterado). "
                       f"Detalhe: {detail}")

    # Grava de verdade: backup + troca atômica do arquivo de destino.
    backup = target_real.with_name(target_real.name + ".br-translator.bak")
    staged = target_real.with_name(target_real.name + ".br-translator.new")
    try:
        shutil.copy2(target_real, backup)
        _write_like(staged, new_target, target_real)
        os.replace(staged, target_real)
    except OSError as exc:
        staged.unlink(missing_ok=True)
        return False, f"Não foi possível atualizar {target_real}: {exc}"

    # O Niri recarrega sozinho ao salvar; isto só garante.
    if niri:
        try:
            res = subprocess.run([niri, "msg", "action", "load-config-file"],
                                 capture_output=True, text=True, timeout=5)
            _log(f"niri msg action load-config-file → código {res.returncode} "
                 f"{(res.stderr or res.stdout or '').strip()[-200:]}")
        except (OSError, subprocess.TimeoutExpired) as exc:
            _log(f"niri msg action load-config-file não rodou: {exc}")
    return True, f"Regra adicionada em {target_real} (backup: {backup.name})."
