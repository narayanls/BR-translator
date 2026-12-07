# -*- coding: utf-8 -*-
"""Modo de depuração (br-translator --debug ou BR_TRANSLATOR_DEBUG=1).

Imprime no terminal tudo o que influencia a transparência do fundo:

- sessão: Wayland ou X11 (XWayland/xwayland-satellite não têm transparência),
  se o display é composto e aceita alfa;
- versões de GTK/libadwaita, tema e o ~/.config/gtk-4.0/gtk.css (temas como
  o do Noctalia ficam ali e podem redefinir o fundo da janela);
- o CSS de opacidade que o app aplicou;
- no Niri: versão, a janela do app vista pelo Niri, onde está o config.kdl,
  se a regra draw-border-with-background false foi encontrada e as linhas do
  config que mexem com fundo, borda, focus ring, blur e opacidade;
- **o teste decisivo**: o app renderiza a própria janela num PNG e mede o
  alfa dos pixels. Se o fundo sai com alfa 255 o problema está no app/tema
  (o GTK está pintando opaco); se sai translúcido o GTK fez a parte dele e o
  cinza vem do compositor.
"""

import os
import shutil
import subprocess
import sys
from collections import Counter

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Graphene", "1.0")
from gi.repository import Adw, Gdk, GLib, Graphene, Gtk  # noqa: E402

import core  # noqa: E402

ENV_VAR = "BR_TRANSLATOR_DEBUG"
PREFIX = f"[{core.APP_NAME} debug]"

_window = None
_check_source = 0


def enabled() -> bool:
    return os.environ.get(ENV_VAR, "").strip().lower() not in ("", "0", "false", "no")


def log(msg: str) -> None:
    if enabled():
        for line in str(msg).splitlines() or [""]:
            print(f"{PREFIX} {line}", file=sys.stderr, flush=True)


def _section(title: str) -> None:
    log("")
    log(f"── {title} " + "─" * max(0, 60 - len(title)))


def _run(cmd, timeout=4):
    """Executa um comando e devolve a saída (ou a mensagem de erro)."""
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, str(exc)
    out = (res.stdout or "").strip() or (res.stderr or "").strip()
    return res.returncode, out


# -- relatório de ambiente -------------------------------------------------------
def report_environment(config) -> None:
    if not enabled():
        return
    from . import compositor
    from .utils import normalize_opacity

    _section("Sessão")
    for var in ("XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP",
                "WAYLAND_DISPLAY", "DISPLAY", "NIRI_SOCKET", "GDK_BACKEND",
                "GSK_RENDERER", "GTK_THEME", "NIRI_CONFIG"):
        log(f"{var} = {os.environ.get(var, '(não definida)')}")
    display = Gdk.Display.get_default()
    kind = type(display).__name__ if display else "nenhum"
    log(f"Display GDK: {kind}")
    if display is not None:
        log(f"  composto: {display.is_composited()} · aceita alfa (rgba): {display.is_rgba()}")
        if "X11" in kind:
            log("  ATENÇÃO: o app está rodando como X11 (XWayland). Lá não há "
                "transparência; rode com GDK_BACKEND=wayland.")
    log(f"Compositor detectado como Niri: {compositor.is_niri()}")

    _section("GTK / libadwaita / tema")
    log(f"GTK {Gtk.get_major_version()}.{Gtk.get_minor_version()}.{Gtk.get_micro_version()}"
        f" · libadwaita {Adw.get_major_version()}.{Adw.get_minor_version()}."
        f"{Adw.get_micro_version()}")
    settings = Gtk.Settings.get_default()
    if settings is not None:
        log(f"gtk-theme-name = {settings.props.gtk_theme_name}")
    sm = Adw.StyleManager.get_default()
    log(f"Esquema de cores: {sm.get_color_scheme().value_nick} · escuro: {sm.get_dark()}")
    _report_user_css()

    _section("Opacidade")
    raw = config.get("window_opacity")
    log(f"window_opacity no config: {raw!r} → aplicado: {normalize_opacity(raw)}%")

    if compositor.is_niri():
        _report_niri()


def _report_user_css() -> None:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    for name in ("gtk.css", "gtk-dark.css"):
        path = os.path.join(base, "gtk-4.0", name)
        if not os.path.exists(path):
            log(f"{path}: não existe")
            continue
        real = os.path.realpath(path)
        extra = f" → {real}" if real != path else ""
        try:
            with open(real, encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()
        except OSError as exc:
            log(f"{path}{extra}: não foi possível ler ({exc})")
            continue
        log(f"{path}{extra}: {len(lines)} linhas")
        shown = 0
        for i, line in enumerate(lines, 1):
            s = line.strip()
            if not s or s.startswith(("/*", "*", "//")):
                continue
            hit = ("window_bg_color" in s or "--window-bg-color" in s or "@import" in s
                   or (("window" in s or ".background" in s) and "{" in s))
            if hit:
                log(f"  {i:>4}: {s[:150]}")
                shown += 1
                if shown >= 25:
                    log("  … (mais linhas omitidas)")
                    break


def _report_niri() -> None:
    from . import compositor

    _section("Niri")
    niri = shutil.which("niri")
    log(f"Executável: {niri or 'não encontrado no PATH'}")
    if niri:
        _code, out = _run([niri, "msg", "version"])
        log(out or "(sem resposta do niri msg version)")
        code, out = _run([niri, "msg", "--json", "windows"])
        if code == 0 and out:
            try:
                import json
                wins = [w for w in json.loads(out) if w.get("app_id") == core.APP_ID]
                if wins:
                    for w in wins:
                        log(f"Janela do app no Niri: id={w.get('id')} "
                            f"app_id={w.get('app_id')} flutuante={w.get('is_floating')} "
                            f"focada={w.get('is_focused')}")
                else:
                    log(f"O Niri ainda não lista janela com app_id={core.APP_ID} "
                        "(normal antes da janela abrir)")
            except ValueError:
                log("Não consegui ler a saída de niri msg --json windows")
        else:
            log(f"niri msg --json windows falhou: {out}")

    info = compositor.describe_niri_config()
    log(f"config.kdl: {info['path']}")
    if not info["files"]:
        log("  nenhum arquivo de configuração encontrado/legível")
    for f in info["files"]:
        log(f"  lido: {f}")
    log(f"Regra draw-border-with-background false para o app: {info['state']}")
    for where, block in info["rules"]:
        log(f"  regra encontrada em {where}: {block}")
    if info["lines"]:
        log("Linhas do config que afetam fundo/borda/blur/opacidade:")
        for where, text in info["lines"]:
            log(f"  {where}: {text}")
    if info["state"] != compositor.APPLIED:
        log("→ Sem a regra o Niri pinta o focus ring/borda ATRÁS da janela.")
        log(f"“Corrigir” gravaria a regra em: {info['target']}")
    log("Dica: `niri msg action debug-toggle-opaque-regions` pinta de azul o que o "
        "Niri considera opaco. Se a janela do app ficar azul, o GTK está "
        "declarando a janela opaca.")


# -- teste de pixels -------------------------------------------------------------
def watch_window(win) -> None:
    """Agenda a medição de alfa quando a janela aparece."""
    global _window
    if not enabled():
        return
    _window = win
    if win.get_mapped():
        schedule_render_check()
    else:
        win.connect("map", lambda *_: schedule_render_check())


def schedule_render_check(delay_ms=900) -> None:
    """(Re)agenda a medição; usado também quando a opacidade muda."""
    global _check_source
    if not enabled() or _window is None:
        return
    if _check_source:
        GLib.source_remove(_check_source)
    _check_source = GLib.timeout_add(delay_ms, _render_check)


def _render_check():
    global _check_source
    _check_source = 0
    win = _window
    try:
        _measure(win)
    except Exception as exc:  # noqa: BLE001 — depuração nunca derruba o app
        log(f"Teste de pixels falhou: {type(exc).__name__}: {exc}")
    return GLib.SOURCE_REMOVE


def _png_path() -> str:
    base = os.environ.get("XDG_RUNTIME_DIR") or GLib.get_tmp_dir()
    return os.path.join(base, "br-translator-debug.png")


def _measure(win) -> None:
    from .utils import current_opacity

    _section("Teste de pixels (o que o GTK realmente pinta)")
    w, h = win.get_width(), win.get_height()
    renderer = win.get_renderer()
    if renderer is None or w <= 0 or h <= 0:
        log("Janela ainda sem tamanho/renderer; tente de novo mexendo na opacidade.")
        return
    log(f"Renderer: {type(renderer).__name__} · janela {w}×{h}")

    snap = Gtk.Snapshot.new()
    Gtk.WidgetPaintable.new(win).snapshot(snap, w, h)
    node = snap.to_node()
    if node is None:
        log("Snapshot vazio (a janela não desenhou nada).")
        return
    tex = renderer.render_texture(node, Graphene.Rect().init(0, 0, w, h))
    png = _png_path()
    try:
        tex.save_to_png(png)
        log(f"Imagem da janela salva em {png} (fundo xadrez no visualizador = transparente)")
    except Exception as exc:  # noqa: BLE001
        log(f"Não foi possível salvar o PNG: {exc}")

    if not hasattr(Gdk, "TextureDownloader"):  # GTK < 4.10
        log("GTK < 4.10: sem medição de alfa; confira o PNG.")
        return
    dl = Gdk.TextureDownloader.new(tex)
    dl.set_format(Gdk.MemoryFormat.R8G8B8A8)  # alfa não pré-multiplicado
    gbytes, stride = dl.download_bytes()
    data = gbytes.get_data()
    tw, th = tex.get_width(), tex.get_height()

    def sample(xs, ys):
        px, alphas = Counter(), Counter()
        for y in ys:
            row = y * stride
            for x in xs:
                i = row + x * 4
                a = data[i + 3]
                alphas[a] += 1
                px[(data[i], data[i + 1], data[i + 2], a)] += 1
        return px, alphas

    ys = range(th // 4, th - th // 4)
    # Fundo da janela: as margens laterais de 12 px entre a borda e os balões.
    bg_px, bg_alpha = sample([x for x in range(3, 9)] + [x for x in range(tw - 9, tw - 3)], ys)
    # Referência: o miolo do balão de texto da esquerda (deve ser opaco).
    _pane_px, pane_alpha = sample(range(tw // 8, tw // 3, 3), range(th // 3, th // 2, 3))

    expected = round(current_opacity() * 255 / 100)
    log(f"Opacidade pedida: {current_opacity()}% (alfa esperado ≈ {expected})")
    total = sum(bg_alpha.values()) or 1
    log("Fundo da janela (margens laterais) — alfas mais comuns:")
    for a, n in bg_alpha.most_common(4):
        log(f"  alfa {a:>3}: {100 * n / total:5.1f}% dos pixels")
    (r, g, b, a), n = bg_px.most_common(1)[0]
    log(f"  cor mais comum: rgba({r}, {g}, {b}, {a}) = #{r:02x}{g:02x}{b:02x}")
    log(f"Balão de texto (referência, deve ser opaco): alfa {pane_alpha.most_common(1)[0][0]}")

    dominant = bg_alpha.most_common(1)[0][0]
    if current_opacity() >= 100:
        log("Conclusão: opacidade em 100%, nada a testar. Baixe a opacidade nas "
            "Preferências para medir de novo.")
    elif dominant >= 250:
        log("Conclusão: o GTK está pintando o fundo OPACO. O problema é do app/tema "
            "(algum CSS está vencendo o de transparência), não do compositor.")
    elif abs(dominant - expected) <= 8:
        log("Conclusão: o GTK pinta o fundo translúcido como deveria. Se aparece "
            "cinza na tela, é o compositor pintando algo atrás da janela "
            "(no Niri: focus ring/borda com fundo, blur sem xray ou cor de fundo "
            "do workspace).")
    else:
        log(f"Conclusão: fundo com alfa {dominant}, diferente do esperado ({expected}). "
            "Mande este log e o PNG para análise.")
