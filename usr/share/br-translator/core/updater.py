# -*- coding: utf-8 -*-
"""
Verificação, download e instalação de atualizações do BR-translator.

Fluxo:
  1. Lê a versão instalada do version.txt que fica ao lado de core/ e ui/
     (/usr/share/br-translator no pacote nativo, /app/share/br-translator no
     Flatpak). Sem version.txt o app está rodando do código-fonte.
  2. Consulta a API do GitHub para obter a última release
  3. Compara as versões (semver simples, com revisão do pacote)
  4. Se houver atualização, detecta o sistema e baixa o pacote correto
  5. Instala o pacote:
       - Arch/Debian: gerenciador nativo (pacman -U / apt-get install),
         elevando privilégio via pkexec (ou terminal + sudo como fallback)
       - Flatpak: `flatpak install --bundle` rodando no HOST, via
         flatpak-spawn (exige --talk-name=org.freedesktop.Flatpak no manifesto)

Só usa a biblioteca padrão (urllib), como o resto do app.

Licença: GPL-3.0-or-later
"""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

try:  # tradução opcional: basta criar core/i18n.py com uma função _()
    from .i18n import _  # type: ignore
except ImportError:  # pragma: no cover
    def _(text: str) -> str:
        return text

from .translator import APP_ID, APP_NAME, REPO_URL, VERSION

logger = logging.getLogger(__name__)

# Arquivo gravado pelo PKGBUILD (e futuros build-deb.sh / manifesto Flatpak)
# com a versão do pacote. Fica na raiz do app, ao lado de core/ e ui/ — por
# isso o caminho é relativo a este arquivo: dá
# /usr/share/br-translator/version.txt no pacote nativo e
# /app/share/br-translator/version.txt dentro do Flatpak.
VERSION_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "version.txt"
)

# Repositório "dono/nome" — tirado da URL do projeto.
GITHUB_REPO = REPO_URL.rstrip("/").split("github.com/", 1)[-1]
# Pode ser trocado por variável de ambiente (útil para testes/forks).
GITHUB_API = os.environ.get(
    "BR_TRANSLATOR_RELEASES_API",
    f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
)
RELEASES_PAGE = f"{REPO_URL}/releases/latest"

# O GitHub exige um User-Agent descritivo; sem ele a API costuma responder 403.
USER_AGENT = f"br-translator-update-checker/{VERSION} (+{REPO_URL})"

# Nome do pacote, usado para extrair a versão do nome do asset.
PKG_NAME = "br-translator"

# Segundos para o terminal começar a rodar o script de instalação.
TERMINAL_START_TIMEOUT = 30


# ── Detecção de sistema ───────────────────────────────────────────────────────

# Gravado pelo Flatpak na raiz de toda sandbox; a seção [Instance] traz o
# caminho real da instalação (app-path).
FLATPAK_INFO = "/.flatpak-info"


def running_in_flatpak() -> bool:
    """True se este processo está rodando dentro da sandbox do Flatpak."""
    return os.path.exists(FLATPAK_INFO) or bool(os.environ.get("FLATPAK_ID"))


def _detect_system() -> str:
    """Retorna 'flatpak', 'arch', 'deb' ou 'unknown'."""
    # Flatpak vem primeiro: dentro da sandbox não existe pacman nem dpkg, e o
    # pacote certo a baixar é o bundle .flatpak, qualquer que seja a distro.
    if running_in_flatpak():
        return "flatpak"
    # Arch/BigLinux/Manjaro/CachyOS: pacman disponível
    if shutil.which("pacman"):
        return "arch"
    # Debian/Ubuntu/Mint/Zorin: dpkg disponível
    if shutil.which("dpkg"):
        return "deb"
    return "unknown"


def _asset_suffix(system: str) -> str:
    if system == "flatpak":
        return ".flatpak"
    return ".pkg.tar.zst" if system == "arch" else ".deb"


def _version_from_asset_name(name: str) -> Optional[str]:
    """
    Extrai a versão do nome do asset — ou seja, a versão REAL do pacote
    (pkgver), que é o que o version.txt registra após a instalação.

      br-translator-0.2.0-1-any.pkg.tar.zst        ->  0.2.0-1
      br-translator_0.2.0_all.deb                  ->  0.2.0
      br-translator-0.2.0.flatpak                  ->  0.2.0
      io.github.narayanls.br-translator.flatpak    ->  None (quem chama usa a tag)

    Comparar contra isto (em vez da tag do git) evita o descasamento entre
    o esquema da tag e o esquema do pacote.
    """
    if name.endswith(".pkg.tar.zst"):
        # <pkgname>-<pkgver>-<pkgrel>-<arch>.pkg.tar.zst
        m = re.match(rf"^{re.escape(PKG_NAME)}-(.+)-[^-]+\.pkg\.tar\.zst$", name)
        if m:
            return m.group(1)
    elif name.endswith(".deb"):
        # <pkgname>_<version>_<arch>.deb
        m = re.match(rf"^{re.escape(PKG_NAME)}_(.+?)_[^_]+\.deb$", name)
        if m:
            return m.group(1)
    elif name.endswith(".flatpak"):
        # Aceita qualquer nome que contenha a versão (com ou sem "v" e com
        # revisão opcional): br-translator-0.2.0.flatpak, br-translator-v0.2.0-2.flatpak…
        m = re.search(r"(?<![\d.])v?(\d+(?:\.\d+)+(?:-\d+)?)(?!\.?\d)", name)
        if m:
            return m.group(1)
    return None


# ── Leitura da versão local ───────────────────────────────────────────────────

def read_local_version() -> Optional[str]:
    """Lê a versão instalada do version.txt. Retorna None se não encontrado."""
    try:
        with open(VERSION_FILE, "r", encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def is_installed_package() -> bool:
    """True quando o app veio de um pacote (existe version.txt)."""
    return read_local_version() is not None


def current_version() -> str:
    """Versão para exibir: a do pacote ou, rodando do código-fonte, a embutida."""
    return read_local_version() or VERSION


# ── Comparação de versões ─────────────────────────────────────────────────────

def _split_version(version: str) -> Tuple[tuple, Optional[int]]:
    """
    Separa a versão em (números_da_versão, revisão_do_pacote):

      'v0.1.9.4-1'     -> ((0, 1, 9, 4), 1)
      '0.1.9.4'        -> ((0, 1, 9, 4), None)
      '1:0.1.7-2'      -> ((0, 1, 7), 2)      (epoch descartado)

    A revisão é o '-N' final: o pkgrel do Arch ou a revisão do bundle
    Flatpak. Ela fica SEPARADA porque nem todo lado a tem — o .deb, o
    Flatpak e o VERSION embutido trazem só a versão.
    """
    clean = version.strip().lstrip("vV")
    if ":" in clean:  # remove o epoch (ex.: '1:0.1.7')
        clean = clean.split(":", 1)[-1]
    revision: Optional[int] = None
    match = re.match(r"^(.*?)-(\d+)$", clean)
    if match:
        clean, revision = match.group(1), int(match.group(2))
    nums = [int(p) for p in re.split(r"[.\-]", clean) if p.isdigit()]
    return (tuple(nums) if nums else (0,)), revision


def is_newer(remote: str, local: str) -> bool:
    """True se a versão remota for maior que a local.

    Compara primeiro a versão; a revisão do pacote ('-1', '-2'…) só desempata
    quando OS DOIS lados a têm. Assim 'v0.2.0-1' (asset do Arch) contra
    '0.2.0' (sem revisão) não oferece atualização para a mesma versão, e
    'v0.2.0-2' continua mais nova que 'v0.2.0-1' (republicação do pacote).
    """
    (rt, rrev), (lt, lrev) = _split_version(remote), _split_version(local)
    length = max(len(rt), len(lt))
    rt += (0,) * (length - len(rt))
    lt += (0,) * (length - len(lt))
    if rt != lt:
        return rt > lt
    if rrev is not None and lrev is not None:
        return rrev > lrev
    return False


# ── Consulta à API do GitHub ──────────────────────────────────────────────────

def _github_headers() -> Dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    # Opcional: token do GitHub eleva o limite de 60 → 5000 req/hora. Útil em
    # dev para não esbarrar no 403 ao testar repetidamente. Ignorado se ausente.
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("BR_TRANSLATOR_GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def fetch_latest_release(timeout: int = 10) -> Dict[str, Any]:
    """
    Retorna o dict da última release do GitHub.
    Campos relevantes: tag_name, name, body, html_url, assets[].browser_download_url
    """
    req = urllib.request.Request(GITHUB_API, headers=_github_headers())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            # 403 do GitHub é quase sempre limite de requisições por IP
            # (60/hora sem autenticação) ou User-Agent ausente/bloqueado.
            remaining = exc.headers.get("X-RateLimit-Remaining")
            reset = exc.headers.get("X-RateLimit-Reset")
            if remaining == "0" and reset:
                import datetime
                try:
                    when = datetime.datetime.fromtimestamp(int(reset))
                    quando = " " + _("Tente novamente após {time}.").format(time=f"{when:%H:%M}")
                except (ValueError, OSError):
                    quando = ""
                raise RuntimeError(
                    _("Limite de requisições do GitHub atingido (60/hora por IP).") + quando
                ) from None
            raise RuntimeError(
                _("GitHub recusou a requisição (HTTP 403) — possível limite de "
                  "requisições ou User-Agent bloqueado.")
            ) from None
        if exc.code == 404:
            raise RuntimeError(_("Nenhuma versão publicada no GitHub ainda.")) from None
        raise RuntimeError(
            _("GitHub respondeu HTTP {status}.").format(status=exc.code)
        ) from None
    except urllib.error.URLError as exc:
        raise RuntimeError(
            _("Sem conexão com o GitHub: {reason}").format(reason=exc.reason)
        ) from None
    except (socket.timeout, TimeoutError):
        raise RuntimeError(_("Tempo esgotado ao consultar o GitHub.")) from None
    except ValueError:
        raise RuntimeError(_("Resposta inválida do GitHub.")) from None


# ── Download do pacote ────────────────────────────────────────────────────────

def download_asset(
    url: str,
    dest_path: str,
    on_progress: Optional[Callable[[int, int], None]] = None,
    timeout: int = 120,
) -> None:
    """
    Baixa um asset do GitHub para dest_path (gravando primeiro em .part).
    on_progress(bytes_baixados, total_bytes) chamado a cada chunk.
    """
    part = dest_path + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            total = int(response.headers.get("Content-Length") or 0)
            downloaded = 0
            with open(part, "wb") as f:
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
                    downloaded += len(chunk)
                    if on_progress:
                        on_progress(downloaded, total)
        if total and downloaded != total:
            raise RuntimeError(_("Download incompleto ({got} de {total} bytes).").format(
                got=downloaded, total=total))
        os.replace(part, dest_path)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(_("Falha no download (HTTP {status}).").format(status=exc.code)) from None
    except urllib.error.URLError as exc:
        raise RuntimeError(_("Falha no download: {reason}").format(reason=exc.reason)) from None
    finally:
        try:
            os.remove(part)
        except OSError:
            pass


# ── Instalação com o gerenciador de pacotes nativo ────────────────────────────

def _install_argv(system: str, path: str) -> Optional[list]:
    """Monta o comando de instalação nativo (sem o sudo/pkexec)."""
    if system == "arch":
        # Caminho absoluto: o pkexec não herda o PATH e algumas políticas do
        # polkit exigem o caminho completo do programa.
        pacman = shutil.which("pacman") or "pacman"
        return [pacman, "-U", "--noconfirm", path]
    if system == "deb":
        apt = shutil.which("apt-get") or "apt-get"
        return [apt, "install", "-y", path]
    return None


# ── Instalação pelo terminal ──────────────────────────────────────────────────

# Terminais conhecidos, em ordem de preferência, e as opções que vêm antes do
# comando a executar.
TERMINALS: Dict[str, List[str]] = {
    # O Zashterminal digita o comando no shell do usuário (bash, fish…). O "exec"
    # troca esse shell pelo script, e a aba fecha quando ele termina.
    "zashterminal": ["--new-window", "--no-close-after-execute", "-e", "exec"],
    "xdg-terminal-exec": [],
    "konsole": ["-e"],
    "gnome-terminal": ["--"],
    "ptyxis": ["--"],
    "kgx": ["--"],
    "xfce4-terminal": ["-x"],
    "mate-terminal": ["-x"],
    "alacritty": ["-e"],
    "kitty": [],
    "foot": [],
    "ghostty": ["-e"],
    "wezterm": ["start", "--"],
    "tilix": ["-e"],
    "terminator": ["-x"],
    "xterm": ["-e"],
}

# Prefixo para rodar um comando fora da sandbox do Flatpak.
HOST_PREFIX = ["flatpak-spawn", "--host"]

# O resultado vem por arquivos, e não pelo código de saída do terminal: muitos
# terminais usam uma instância única, e o comando que os abre retorna na hora.
_TERMINAL_SCRIPT = r"""#!/usr/bin/env bash
folder=__FOLDER__
# Se a pasta sumiu, o app já desistiu deste terminal: não instala nada.
echo "$$" > "$folder/pid" || exit 1
reported=
report() {
    [ -n "$reported" ] && return
    reported=1
    echo "$1" > "$folder/exit.tmp" && mv "$folder/exit.tmp" "$folder/exit"
}
trap 'report 130' EXIT
trap 'exit 130' HUP INT TERM
printf '%s\n\n' __TITLE__
__COMMAND__
code=$?
report "$code"
if [ "$code" -ne 0 ]; then
    echo
    while read -r -t 0.1 -n 1024 _; do :; done  # descarta o que já foi digitado
    read -r -p __PROMPT__ _
fi
"""


def _installed_commands(names: List[str], host: bool) -> List[str]:
    """Quais destes programas existem (no host, quando em Flatpak)."""
    if not host:
        return [name for name in names if shutil.which(name)]
    check = 'for n; do command -v "$n" >/dev/null && echo "$n"; done; true'
    try:
        proc = subprocess.run(HOST_PREFIX + ["sh", "-c", check, "sh"] + names,
                              capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return proc.stdout.splitlines()


def _terminal_commands(host: bool = False) -> List[List[str]]:
    """Terminais instalados, começando pelo da variável $TERMINAL."""
    try:
        preferred = shlex.split(os.environ.get("TERMINAL", ""))
    except ValueError:
        preferred = []
    installed = _installed_commands(preferred[:1] + list(TERMINALS), host)
    commands = []
    if preferred and preferred[0] in installed:
        commands.append(preferred + TERMINALS.get(os.path.basename(preferred[0]), ["-e"]))
    for name, options in TERMINALS.items():
        if name in installed and [name] + options not in commands:
            commands.append([name] + options)
    return commands


def _run_in_terminal(command: List[str], base_dir: Optional[str] = None,
                     host: bool = False) -> Optional[int]:
    """Roda o comando num terminal e espera ele terminar.

    Retorna o código de saída, ou None se nenhum terminal pôde ser aberto. Com
    host=True (Flatpak) o terminal abre fora da sandbox; base_dir precisa ter o
    mesmo caminho dos dois lados.
    """
    if base_dir is None:
        runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
        base_dir = runtime_dir if runtime_dir and os.path.isdir(runtime_dir) else None
    prefix = HOST_PREFIX if host else []
    for terminal in _terminal_commands(host):
        # Pasta só do usuário (0700) e nova a cada tentativa: apagá-la impede que
        # um terminal lento comece a instalar depois que o app já desistiu dele.
        folder = tempfile.mkdtemp(prefix=f"{PKG_NAME}-", dir=base_dir)
        try:
            script = os.path.join(folder, "install.sh")
            with open(script, "w", encoding="utf-8") as handle:
                handle.write(
                    _TERMINAL_SCRIPT
                    .replace("__FOLDER__", shlex.quote(folder))
                    .replace("__TITLE__", shlex.quote(
                        _("Atualizando o {app}").format(app=APP_NAME)))
                    .replace("__PROMPT__", shlex.quote(_("Pressione Enter para fechar…") + " "))
                    .replace("__COMMAND__", " ".join(shlex.quote(a) for a in command))
                )
            logger.info("Abrindo o terminal: %s", " ".join(terminal))
            try:
                process = subprocess.Popen(prefix + terminal + ["bash", script],
                                           stdin=subprocess.DEVNULL, start_new_session=True)
            except OSError as exc:
                logger.warning("%s não abriu: %s", terminal[0], exc)
                continue
            code = _wait_script(process, folder, host)
            logger.info("%s terminou com o código %s", terminal[0], code)
            if code is not None:
                return code
        finally:
            shutil.rmtree(folder, ignore_errors=True)
    return None


def _wait_script(process: subprocess.Popen, folder: str, host: bool) -> Optional[int]:
    """Código de saída do script, ou None se o terminal não chegou a executá-lo."""
    deadline = time.monotonic() + TERMINAL_START_TIMEOUT
    while True:
        opened = process.poll()
        pid = _read_int(os.path.join(folder, "pid"))
        alive = pid is not None and _is_alive(pid, host)
        # Lido por último: se existe, vale mais que os outros sinais.
        code = _read_int(os.path.join(folder, "exit"))
        if code is not None:
            return code
        if pid is None:
            if opened not in (None, 0) or time.monotonic() > deadline:
                return None
        elif not alive:
            return 130  # o terminal foi fechado à força, sem registrar o resultado
        time.sleep(2 if host else 0.3)  # no host, cada verificação abre um processo


def _read_int(path: str) -> Optional[int]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return int(handle.read())
    except (OSError, ValueError):
        return None


def _is_alive(pid: int, host: bool) -> bool:
    if host:  # a sandbox não enxerga os processos do host
        try:
            return subprocess.run(HOST_PREFIX + ["kill", "-0", str(pid)],
                                  capture_output=True, timeout=10).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


# ── Instalação do bundle no Flatpak ───────────────────────────────────────────

def _download_dir(system: str) -> str:
    """Pasta onde o pacote é baixado.

    No Flatpak o /tmp é privado da sandbox: o `flatpak` do host não enxergaria
    o arquivo. Já a pasta de cache do app (~/.var/app/<id>/cache) existe com o
    MESMO caminho dentro e fora da sandbox, então é para lá que o bundle vai.
    """
    if system != "flatpak":
        return tempfile.gettempdir()
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    path = os.path.join(base, PKG_NAME, "updates")
    os.makedirs(path, exist_ok=True)
    return path


def _flatpak_scope() -> str:
    """'--user' ou '--system', conforme onde ESTA instalação está.

    Atualizar na instalação errada criaria uma segunda cópia do app em vez de
    substituir a que está rodando.
    """
    app_path = ""
    try:
        with open(FLATPAK_INFO, "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("app-path="):
                    app_path = line.split("=", 1)[1].strip()
                    break
    except OSError:
        pass
    return "--system" if app_path.startswith("/var/lib/flatpak/") else "--user"


def _install_flatpak_bundle(
    path: str,
    on_status: Optional[Callable[[str], None]] = None,
) -> Tuple[bool, str]:
    """Instala o bundle .flatpak por cima da versão atual.

    O binário `flatpak` não existe dentro da sandbox: o comando roda no host
    via flatpak-spawn. `flatpak install --bundle` sobre um app já instalado
    funciona como atualização (mesma origem, novo commit).
    """
    if not shutil.which("flatpak-spawn"):
        return False, _("flatpak-spawn não encontrado dentro da sandbox.")

    scope = _flatpak_scope()
    # IMPORTANTE: NÃO usar --noninteractive no escopo --system. Essa flag faz
    # o flatpak-system-helper consultar o polkit SEM permitir interação, e a
    # ação org.freedesktop.Flatpak.install-bundle (que exige senha de admin)
    # é negada na hora, sem abrir a janela de senha. O -y já basta para não
    # haver perguntas no terminal.
    argv = ["flatpak-spawn", "--host", "flatpak", "install", scope, "-y"]
    if scope == "--user":
        argv.append("--noninteractive")  # --user não passa pelo polkit
    argv += ["--bundle", path]

    if on_status:
        on_status(
            _("Instalando… confirme a senha de administrador na janela do sistema.")
            if scope == "--system" else _("Instalando a nova versão…")
        )
    logger.info("Instalando via flatpak: %s", " ".join(argv))
    try:
        proc = subprocess.run(argv, capture_output=True, text=True)
    except Exception as exc:  # pylint: disable=broad-except
        return False, _("Falha ao iniciar o flatpak: {error}").format(error=exc)

    if proc.returncode == 0:
        return True, ""

    output = "\n".join(
        part.strip() for part in (proc.stderr, proc.stdout) if part and part.strip()
    )
    logger.warning("flatpak falhou (%s):\n%s", proc.returncode, output)

    if "org.freedesktop.Flatpak" in output and "not allowed" not in output:
        # flatpak-spawn não conseguiu falar com o host.
        return False, (
            _("Este Flatpak não tem permissão para instalar atualizações "
              "(falta --talk-name=org.freedesktop.Flatpak). Baixe o arquivo "
              ".flatpak na página de releases e instale manualmente.")
        )

    if scope == "--system" and _looks_like_auth_failure(output):
        # Sem agente polkit gráfico alcançável (ou senha negada): tenta num
        # terminal do host, onde o próprio `flatpak` pede a senha.
        ok, msg = _install_flatpak_bundle_in_terminal(path, scope, on_status)
        if ok:
            return True, ""
        manual = f"flatpak install {scope} --bundle {shlex.quote(path)}"
        return False, msg or (
            _("O sistema não autorizou a instalação. Instale manualmente com:")
            + "\n" + manual
        )

    return False, _flatpak_error_detail(output) or (
        _("flatpak retornou código {code}.").format(code=proc.returncode)
    )


def _flatpak_error_detail(output: str) -> str:
    """Escolhe a linha útil da saída do flatpak (ignora avisos da GLib)."""
    lines = [
        ln.strip() for ln in output.splitlines()
        if ln.strip() and not re.search(r"\b\w+-(CRITICAL|WARNING|DEBUG)\b", ln)
    ]
    for ln in reversed(lines):
        if re.match(r"(?i)^(error|erro)\b", ln):
            return ln
    return lines[-1] if lines else ""


def _looks_like_auth_failure(output: str) -> bool:
    low = output.lower()
    return any(s in low for s in (
        "not allowed for user", "not authorized", "authorization",
        "g_propagate_error",  # recusa do polkit em versões antigas do flatpak
    ))


def _install_flatpak_bundle_in_terminal(
    path: str,
    scope: str,
    on_status: Optional[Callable[[str], None]] = None,
) -> Tuple[bool, str]:
    if on_status:
        on_status(_("Instalando… digite sua senha no terminal que abriu."))
    # O script fica na mesma pasta do bundle (cache do app), que tem o mesmo
    # caminho dentro e fora da sandbox.
    code = _run_in_terminal(
        ["flatpak", "install", scope, "-y", "--bundle", path],
        base_dir=os.path.dirname(path), host=True,
    )
    if code is None:
        return False, ""
    if code == 0:
        return True, ""
    return False, _("A instalação não foi concluída (verifique o terminal).")


def install_package(
    path: str,
    system: str,
    on_status: Optional[Callable[[str], None]] = None,
) -> Tuple[bool, str]:
    """
    Instala o pacote baixado usando o gerenciador nativo, com elevação de
    privilégio. Retorna (sucesso, mensagem_de_erro).

    No Flatpak, instala o bundle pelo `flatpak` do host (ver
    _install_flatpak_bundle). Nos pacotes nativos, a estratégia é:
      1. pkexec  → prompt gráfico de senha, código de saída real (preferido)
      2. terminal + sudo → fallback quando não há agente polkit/pkexec
    """
    if system == "flatpak":
        return _install_flatpak_bundle(path, on_status=on_status)

    argv = _install_argv(system, path)
    if argv is None:
        return False, _("Sistema não suportado para instalação automática.")

    # 1) pkexec: janela gráfica de senha e código de saída confiável.
    if shutil.which("pkexec"):
        if on_status:
            on_status(_("Instalando… confirme a senha de administrador na janela do sistema."))
        logger.info("Instalando via pkexec: %s", " ".join(argv))
        try:
            # Sem agente gráfico, o pkexec tentaria pedir a senha em /dev/tty:
            # falha se o app foi aberto pelo menu e, se foi aberto por um
            # terminal, fica esperando a senha onde o usuário não está olhando.
            proc = subprocess.run(["pkexec", "--disable-internal-agent"] + argv,
                                  capture_output=True, text=True)
        except Exception as exc:  # pylint: disable=broad-except
            return False, _("Falha ao iniciar o instalador: {error}").format(error=exc)

        if proc.returncode == 0:
            return True, ""
        if proc.returncode == 126:
            return False, _("Autenticação cancelada pelo usuário.")
        logger.warning("pkexec saiu com %s: %s", proc.returncode, (proc.stderr or "").strip())
        if proc.returncode == 127 and "Not authorized" in (proc.stderr or ""):
            return False, _("A autorização não foi concedida.")
        if proc.returncode != 127:
            # 127 = pkexec sem condições de pedir a senha (sem agente polkit,
            # sem D-Bus…) → tenta terminal. Outro código é erro do pacman/apt.
            detail = (proc.stderr or proc.stdout or "").strip()
            detail = detail.splitlines()[-1] if detail else ""
            return False, detail or _("Instalador retornou código {code}.").format(
                code=proc.returncode)

    # 2) Fallback: sudo num terminal (sem sudo, o próprio pkexec: no terminal
    #    ele tem um /dev/tty para pedir a senha).
    command = ["sudo" if shutil.which("sudo") else "pkexec"] + argv
    if on_status:
        on_status(_("Instalando… digite sua senha no terminal que abriu."))
    code = _run_in_terminal(command)
    if code is None:
        manual = "sudo " + " ".join(shlex.quote(a) for a in argv)
        return False, (
            _("O sistema não tem uma janela de senha (agente polkit) e nenhum "
              "terminal pôde ser aberto. Instale manualmente com:") + "\n" + manual
        )
    if code == 0:
        return True, ""
    return False, _("A instalação não foi concluída (verifique o terminal).")


# ── Verificação completa (roda em thread) ─────────────────────────────────────

class UpdateChecker:
    def __init__(self, current: Optional[str] = None) -> None:
        self._system = _detect_system()
        self._local = read_local_version()
        # Versão embutida no app, usada quando o version.txt não existe
        # (rodando do código-fonte, sem pacote instalado).
        self._fallback = current or VERSION

    @property
    def system(self) -> str:
        return self._system

    @property
    def installed(self) -> bool:
        """True se o app veio de um pacote (só então dá para instalar sozinho)."""
        return self._local is not None

    @property
    def local_version(self) -> str:
        return self._local or self._fallback

    @property
    def can_install(self) -> bool:
        return self.installed and self._system in ("arch", "deb", "flatpak")

    def check_async(
        self,
        on_update_available: Callable[[Dict[str, Any], str, str], None],
        on_no_update: Optional[Callable[[str], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ) -> None:
        """
        Verifica atualizações em background.
        Chama on_update_available(release, versão_local, versão_remota) se houver
        update, on_no_update(versão_local) se não houver, on_error(msg) em falha.
        Todos os callbacks são chamados na thread de trabalho — use GLib.idle_add
        na camada de UI para atualizar a interface.
        """
        threading.Thread(
            target=self._worker,
            args=(on_update_available, on_no_update, on_error),
            daemon=True,
        ).start()

    def _worker(self, on_update_available, on_no_update, on_error) -> None:
        try:
            local = self.local_version
            release = fetch_latest_release()
            remote_tag = release.get("tag_name", "")

            # No Flatpak só existe atualização quando a release traz o bundle.
            if self._system == "flatpak" and self.installed and not self.find_asset_url(release):
                logger.info("Release %s ainda não tem bundle .flatpak.", remote_tag)
                if on_no_update:
                    on_no_update(local)
                return

            # Instalado: compara com a versão REAL do pacote (nome do asset),
            # que é o que o version.txt guarda. Do código-fonte: compara a tag
            # com o VERSION embutido.
            if self.installed:
                remote = self.remote_version(release) or remote_tag
            else:
                remote = remote_tag
            if not remote:
                raise RuntimeError(_("GitHub não retornou uma versão utilizável."))

            logger.info("Comparando versões — local: %s | remota: %s (tag: %s)",
                        local, remote, remote_tag)
            if is_newer(remote, local):
                on_update_available(release, local, remote)
            elif on_no_update:
                on_no_update(local)
        except Exception as exc:  # pylint: disable=broad-except
            logger.warning("Verificação de update falhou: %s", exc)
            if on_error:
                on_error(str(exc))

    def remote_version(self, release: Dict[str, Any]) -> Optional[str]:
        """Versão do asset correspondente ao sistema atual (= pkgver)."""
        suffix = _asset_suffix(self._system)
        for asset in release.get("assets") or []:
            name = asset.get("name", "")
            if name.endswith(suffix):
                version = _version_from_asset_name(name)
                if version:
                    return version
        return None

    def find_asset_url(self, release: Dict[str, Any]) -> Optional[str]:
        """Retorna a URL do asset correto para o sistema atual."""
        suffix = _asset_suffix(self._system)
        for asset in release.get("assets") or []:
            if asset.get("name", "").endswith(suffix):
                return asset.get("browser_download_url")
        return None

    def download_and_install(
        self,
        release: Dict[str, Any],
        on_progress: Optional[Callable[[int, int], None]] = None,
        on_status: Optional[Callable[[str], None]] = None,
        on_done: Optional[Callable[[str], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ) -> None:
        """
        Baixa o pacote (em /tmp, ou no cache do app quando em Flatpak) e o
        instala com o gerenciador nativo / `flatpak install --bundle`.
        Todos os callbacks são chamados na thread de trabalho.
        """
        url = self.find_asset_url(release)
        if not url:
            if on_error:
                on_error(_("Nenhum pacote encontrado para este sistema ({suffix}).").format(
                    suffix=_asset_suffix(self._system)))
            return

        filename = os.path.basename(url.split("?", 1)[0]) or f"{PKG_NAME}{_asset_suffix(self._system)}"
        dest = os.path.join(_download_dir(self._system), filename)

        def worker() -> None:
            keep_package = False
            try:
                if on_status:
                    on_status(_("Baixando {name}…").format(name=filename))
                download_asset(url, dest, on_progress=on_progress)
                success, message = install_package(dest, self._system, on_status=on_status)
                if success:
                    if on_done:
                        on_done(dest)
                else:
                    # A mensagem traz um comando manual que usa o arquivo.
                    keep_package = dest in message
                    if on_error:
                        on_error(message)
            except Exception as exc:  # pylint: disable=broad-except
                if on_error:
                    on_error(str(exc))
            finally:
                # Não deixa pacotes acumulando a cada atualização.
                if not keep_package:
                    try:
                        os.remove(dest)
                    except OSError:
                        pass

        threading.Thread(target=worker, daemon=True).start()


def restart_command(main_path: str) -> Optional[list]:
    """Comando para reabrir o app depois de atualizar (None no Flatpak: a
    sandbox em execução continua presa à versão antiga até ser fechada)."""
    if running_in_flatpak():
        return None
    import sys
    return [sys.executable, main_path]


__all__ = [
    "APP_ID", "APP_NAME", "RELEASES_PAGE", "UpdateChecker", "current_version",
    "fetch_latest_release", "install_package", "is_installed_package", "is_newer",
    "read_local_version", "restart_command", "running_in_flatpak",
]
