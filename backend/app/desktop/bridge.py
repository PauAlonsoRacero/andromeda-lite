"""bridge.py — PMN-019: comandos nativos y menú, siempre por `command_id` + argumentos TIPADOS.

Reglas (§5/§6 del maestro):
  · El puente NO ejecuta Python/shell/JS arbitrario ni «evaluate» a petición del contenido: solo un `command_id` de una
    lista cerrada y argumentos validados contra un esquema.
  · Solo una ventana de confianza (origen = nuestro servidor local, ventana principal o dock) puede invocarlo. Artefactos y
    MCP Apps (otro origen, iframe sandbox, `about:blank`, `file:`, `data:`) quedan fuera: fallan cerrados.
  · NINGÚN comando aprueba efectos: `approve*`/`grant*`/`allow*` no existen y se rechazan aunque se añadan por error.
  · Menú = proyección del registro de comandos (frontend/src/services/commands.js). Los ids «web» deben existir allí
    (lo comprueba tests/test_pmn_desktop.py leyendo commands.js). pywebview 6.2.1 `Menu/MenuAction/MenuSeparator` NO tiene
    aceleradores, roles ni estado habilitado/marcado: el menú no puede duplicar un atajo (no registra ninguno) y no hay
    «Edición» propia (se conserva la nativa del SO).
NO probado: ningún SO real ni WKWebView/WebView2; si pywebview inyecta `api` en iframes hijos NO está verificado.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

# kind "native": lo resuelve Python; kind "web": se reenvía al registro JS (execute()).
COMMANDS: dict[str, dict] = {
    "window.minimize": {"kind": "native", "args": {}},
    "window.close": {"kind": "native", "args": {}},
    "app.quit": {"kind": "native", "args": {}},
    "app.palette.toggle": {"kind": "web", "args": {}},
    "app.settings.toggle": {"kind": "web", "args": {}},
    "app.emergency.stop": {"kind": "web", "args": {}},
}
_FORBIDDEN_FRAGMENTS = ("approve", "grant", "allow", "exec", "eval", "shell", "run_script")
TRUSTED_WINDOWS = ("main", "dock")
MAX_ARGS = 8


@dataclass(frozen=True)
class Invocation:
    command_id: str
    kind: str
    args: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Rejection:
    reason: str


def is_trusted_url(url: str | None, port: int, *, host_aliases: tuple[str, ...] = ("127.0.0.1", "localhost")) -> bool:
    """¿La URL actual de la ventana es la nuestra (http, host loopback, puerto propio, sin credenciales)?"""
    if not url or not isinstance(url, str) or len(url) > 2048:
        return False
    try:
        u = urlsplit(url)
        return (u.scheme == "http" and u.hostname in host_aliases and u.port == int(port)
                and u.username is None and u.password is None)
    except ValueError:
        return False


def _check_arg(spec: dict, name: str, value) -> bool:
    typ = spec.get("type")
    if typ == "bool":
        return isinstance(value, bool)
    if typ == "int":
        return isinstance(value, int) and not isinstance(value, bool) and spec.get("min", -2**31) <= value <= spec.get("max", 2**31)
    if typ == "enum":
        return isinstance(value, str) and value in spec["values"]
    return False


def validate_invocation(command_id, args=None, *, window_kind: str | None, current_url: str | None, port: int):
    """Devuelve `Invocation` o `Rejection`. Fallar cerrado: ventana desconocida, URL no confiable, id fuera de lista, args raros."""
    if window_kind not in TRUSTED_WINDOWS:
        return Rejection("untrusted-window")
    if not is_trusted_url(current_url, port):
        return Rejection("untrusted-origin")
    if not isinstance(command_id, str) or any(f in command_id.lower() for f in _FORBIDDEN_FRAGMENTS):
        return Rejection("forbidden-command")
    spec = COMMANDS.get(command_id)
    if spec is None:
        return Rejection("unknown-command")
    if args is None:
        args = {}
    if not isinstance(args, dict) or len(args) > MAX_ARGS:
        return Rejection("bad-args")
    schema = spec["args"]
    if set(args) - set(schema):
        return Rejection("unexpected-args")
    for name, s in schema.items():
        if name not in args:
            if s.get("required"):
                return Rejection("missing-args")
            continue
        if not _check_arg(s, name, args[name]):
            return Rejection("bad-arg-type")
    return Invocation(command_id, spec["kind"], dict(args))


# ── menú ─────────────────────────────────────────────────────────────────────────────────────────────────────────
# Claves i18n reutilizadas (pal.*) o nuevas (pmn.menu_*). Los separadores son None.
_MENU_COMMON = [
    ("pmn.menu_view", [("app.palette.toggle", "pal.sc_palette"), ("app.settings.toggle", "pal.sc_settings"),
                       None, ("app.emergency.stop", "pal.stop_all")]),
    ("pmn.menu_window", [("window.minimize", "pmn.menu_minimize"), ("window.close", "pmn.menu_close_window")]),
]


def menu_spec(platform: str) -> list[dict]:
    """Estructura neutra del menú. macOS añade el menú de la app con «Salir»; Windows lo pone en «Archivo» (Alt+F4 es del SO)."""
    top: list[dict] = []
    if platform == "darwin":
        top.append({"titleKey": "pmn.menu_app", "items": [{"id": "app.settings.toggle", "titleKey": "pal.sc_settings"},
                                                          None, {"id": "app.quit", "titleKey": "pmn.menu_quit"}]})
    else:
        top.append({"titleKey": "pmn.menu_file", "items": [{"id": "app.settings.toggle", "titleKey": "pal.sc_settings"},
                                                          None, {"id": "app.quit", "titleKey": "pmn.menu_quit"}]})
    for tkey, items in _MENU_COMMON:
        top.append({"titleKey": tkey, "items": [None if i is None else {"id": i[0], "titleKey": i[1]} for i in items]})
    return top


def menu_command_ids(spec: list[dict]) -> set[str]:
    return {i["id"] for m in spec for i in m["items"] if i}


def to_pywebview_menu(spec: list[dict], dispatch, tr, menu_module):
    """Construye `webview.menu.Menu` (6.2.1: `Menu(title, items)`, `MenuAction(title, fn)`, `MenuSeparator()`).
    Detección de capacidades: si el módulo no ofrece las tres clases, devuelve [] (sin menú) en vez de fallar.
    `dispatch(command_id)` lo implementa el adaptador (pasa por `validate_invocation`); `tr(key)` traduce."""
    need = ("Menu", "MenuAction", "MenuSeparator")
    if menu_module is None or not all(hasattr(menu_module, n) for n in need):
        return []
    out = []
    for m in spec:
        items = []
        for i in m["items"]:
            if i is None:
                items.append(menu_module.MenuSeparator())
            else:
                cid = i["id"]
                items.append(menu_module.MenuAction(tr(i["titleKey"]), lambda cid=cid: dispatch(cid)))
        out.append(menu_module.Menu(tr(m["titleKey"]), items))
    return out


_EN = {"pmn.menu_app": "Andromeda", "pmn.menu_file": "File", "pmn.menu_view": "View", "pmn.menu_window": "Window",
       "pmn.menu_minimize": "Minimize", "pmn.menu_close_window": "Close window", "pmn.menu_quit": "Quit Andromeda",
       "pal.sc_palette": "Open the palette", "pal.sc_settings": "Open settings", "pal.stop_all": "Stop everything"}


def label_resolver(lang: str, i18n_dirs=()):
    """tr(key) para el menú: lee `frontend/src/i18n/<lang>.js` si está (fuente), y si no (binario) cae al inglés incrustado.
    Valores entre comillas dobles (JSON) o simples (solo `\\x`); nunca se evalúa JS."""
    table: dict = {}
    for d in i18n_dirs:
        f = Path(d) / f"{lang}.js"
        try:
            txt = f.read_text(encoding="utf-8")
        except OSError:
            continue
        for k in _EN:
            m = re.search(r"'" + re.escape(k) + r"'\s*:\s*(\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*')", txt)
            if not m:
                continue
            raw = m.group(1)
            try:
                table[k] = json.loads(raw) if raw[0] == '"' else raw[1:-1].replace("\\'", "'")
            except ValueError:
                pass
        break
    return lambda key: table.get(key) or _EN.get(key, key)
