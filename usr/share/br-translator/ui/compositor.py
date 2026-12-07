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
arquivos com `include`) e, só quando o usuário pede, acrescenta a regra ao
config.kdl, validando com `niri validate` e guardando um backup antes.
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
    for inc in re.findall(r'(?<!/-)\binclude\s+"([^"]+)"', clean):
        inc_path = Path(os.path.expanduser(inc))
        if not inc_path.is_absolute():
            inc_path = path.parent / inc_path
        yield from _config_files(inc_path, seen)


def niri_rule_state() -> str:
    path = niri_config_path()
    found = False
    for _file, clean in _config_files(path):
        found = True
        if any(_rule_covers_app(b) for b in _window_rule_blocks(clean)):
            return APPLIED
    return MISSING if found else NO_CONFIG


def needs_niri_fix() -> bool:
    return is_niri() and niri_rule_state() != APPLIED


# -- correção -------------------------------------------------------------------
def apply_niri_rule():
    """Acrescenta a regra ao config.kdl. Retorna (ok, mensagem).

    Roda comandos externos (niri validate): chame fora da thread da interface."""
    path = niri_config_path()
    state = niri_rule_state()
    if state == APPLIED:
        return True, "A regra já está na configuração do Niri."
    if state == NO_CONFIG:
        return False, (f"Não encontrei {path}. Copie a regra e cole na sua "
                       "configuração do Niri.")

    real = path.resolve()  # config.kdl pode ser um link (dotfiles)
    if not os.access(real, os.W_OK) or not os.access(real.parent, os.W_OK):
        return False, (f"Sem permissão para alterar {real} (configuração somente "
                       "leitura, como no NixOS/Home Manager). Copie a regra e "
                       "adicione-a por lá.")
    try:
        text = real.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return False, f"Não foi possível ler {real}: {exc}"

    new_text = text.rstrip("\n") + "\n\n" + NIRI_RULE
    # O temporário fica na mesma pasta: includes relativos continuam válidos.
    tmp = real.with_name(real.name + ".br-translator.tmp")
    try:
        tmp.write_text(new_text, encoding="utf-8")
        shutil.copymode(real, tmp)
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        return False, f"Não foi possível gravar em {real.parent}: {exc}"

    niri = shutil.which("niri")
    if niri:
        try:
            res = subprocess.run([niri, "validate", "-c", str(tmp)],
                                 capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired) as exc:
            res = None
            print(f"[{core.APP_NAME}] niri validate não rodou: {exc}", flush=True)
        if res is not None and res.returncode != 0:
            tmp.unlink(missing_ok=True)
            detail = (res.stderr or res.stdout or "").strip().splitlines()
            detail = detail[-1] if detail else f"código {res.returncode}"
            return False, ("O Niri recusou a configuração (nada foi alterado). "
                           f"Detalhe: {detail}")

    backup = real.with_name(real.name + ".br-translator.bak")
    try:
        shutil.copy2(real, backup)
        os.replace(tmp, real)
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        return False, f"Não foi possível atualizar {real}: {exc}"

    # O Niri recarrega sozinho ao salvar; isto só garante (versões novas).
    if niri:
        try:
            subprocess.run([niri, "msg", "action", "load-config-file"],
                           capture_output=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass
    return True, f"Regra adicionada em {real} (backup: {backup.name})."
