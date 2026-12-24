"""webview_runtime.py — PMN-026: comprobación de runtime/perfil del WebView (lógica pura con sondas inyectadas).

· `pinned_pywebview()` lee la versión fijada en backend/locks/desktop-*.txt (hoy 6.2.1); el código nuevo solo usa APIs que
  existen en esa versión (verificado leyendo webview/menu.py, window.py y __init__.py del tag 6.2.1 en GitHub).
· WebView2 (Windows): el runtime se detecta por el valor `pv` de EdgeUpdate\\Clients\\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}.
  NO hay versión mínima inventada: `MIN_WEBVIEW2` queda en None hasta medirla en un Windows real → estado `unverified-min`.
· Perfil: debe estar bajo el directorio de datos del usuario (escribible), nunca en Program Files / dentro del bundle .app.
NO probado: lectura de registro, presencia de WKWebView/WebView2, perfiles corruptos, instalador/firma/notarización.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

WEBVIEW2_CLIENT_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
MIN_WEBVIEW2: tuple | None = None
_PROTECTED_PREFIXES = ("c:\\program files", "c:\\program files (x86)", "c:\\windows", "/applications/", "/system/", "/usr/")


def pinned_pywebview(lock_text: str) -> str | None:
    m = re.search(r"^pywebview==([0-9][0-9A-Za-z.\-+]*)", lock_text, re.M)
    return m.group(1) if m else None


def parse_version(s) -> tuple | None:
    if not isinstance(s, str) or not re.fullmatch(r"\d+(\.\d+){1,3}", s.strip()):
        return None
    return tuple(int(x) for x in s.strip().split("."))


@dataclass(frozen=True)
class Diagnosis:
    status: str            # ok | missing | outdated | unverified-min | unknown | unsupported
    detail: str = ""
    action_key: str = ""   # clave i18n con el paso accionable (sin descarga silenciosa ni admin por defecto)


def check_runtime(platform: str, *, webview2_version: str | None = None, min_webview2: tuple | None = MIN_WEBVIEW2,
                  wk_available: bool | None = None) -> Diagnosis:
    if platform == "win32":
        if not webview2_version:
            return Diagnosis("missing", "WebView2 Runtime no detectado", "pmn.rt_install_webview2")
        v = parse_version(webview2_version)
        if v is None:
            return Diagnosis("unknown", "versión ilegible", "pmn.rt_diag")
        if min_webview2 is None:
            return Diagnosis("unverified-min", webview2_version, "")
        return Diagnosis("ok" if v >= min_webview2 else "outdated", webview2_version,
                         "" if v >= min_webview2 else "pmn.rt_update_webview2")
    if platform == "darwin":
        if wk_available is None:
            return Diagnosis("unknown", "WKWebView no sondeado", "pmn.rt_diag")
        return Diagnosis("ok" if wk_available else "missing", "WKWebView", "" if wk_available else "pmn.rt_diag")
    return Diagnosis("unsupported", platform, "")


def profile_dir(data_dir: str, channel: str = "stable") -> str:
    """Perfil del WebView. `stable` conserva `webview` (la carpeta que ya usa desktop.py; cambiarla perdería sesión y
    chats en localStorage). Solo un canal distinto de stable usa carpeta propia."""
    return os.path.join(data_dir, "webview" if channel in ("", "stable") else f"webview-{re.sub(r'[^a-z0-9]', '', channel.lower())}")


def validate_profile_location(path: str, data_dir: str, *, platform: str = "linux") -> tuple[bool, str]:
    if not path or not data_dir:
        return False, "empty"
    p = os.path.normcase(os.path.abspath(path)).replace("/", os.sep)
    d = os.path.normcase(os.path.abspath(data_dir)).replace("/", os.sep)
    if not (p == d or p.startswith(d.rstrip(os.sep) + os.sep)):
        return False, "outside-data-dir"
    low = path.replace("/", "\\").lower() if platform == "win32" else path.lower()
    if any(low.startswith(x) for x in _PROTECTED_PREFIXES) and not path.startswith(data_dir):
        return False, "protected-location"
    if ".app/contents" in path.lower():
        return False, "inside-bundle"
    return True, ""


def cache_dirs_only(storage: str, names: set[str], walk=os.walk) -> list[str]:
    """Lo único que se puede borrar para curar caché: directorios con nombre de caché; nunca el perfil entero."""
    out = []
    for raiz, dirs, _ in walk(storage):
        out += [os.path.join(raiz, d) for d in dirs if d in names]
    return out
