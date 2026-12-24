"""core/compat_report.py — PMN-031: informe de compatibilidad de escritorio (solo lectura, sin secretos).

Describe lo que ESTA instalación detecta: versión de la app, runtime (Python/SO/pywebview), motor web si se conoce y funciones con
estado `available | denied | unsupported | unknown`. NO es una prueba de soporte: `validated.real_os` es siempre False aquí, porque
nada de esto se ha ejecutado en un macOS/Windows real por la propia herramienta. Cada sonda es *feature detection* con módulos
inyectables (se prueba sin SO real) y devuelve `unknown` ante cualquier fallo; jamás se inventa un `available`.
Saneado: ni rutas personales, ni nombre de usuario ni de equipo, ni claves; solo nombres y versiones.
"""
from __future__ import annotations

import importlib
import importlib.metadata as md
import importlib.util
import platform
import re
import sys

SCHEMA = 1
STATUSES = ("available", "denied", "unsupported", "unknown")
WEBVIEW2_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"          # runtime evergreen de WebView2 (clave de EdgeUpdate)
_SECRETISH = re.compile(r"(?i)(sk-[A-Za-z0-9_-]{8,}|bearer\s+[A-Za-z0-9._-]{8,}|(?:api[_-]?key|token|secret|password)\s*[=:]\s*\S+)")
_HOME = re.compile(r"(?i)(/Users/[^/\s]+|/home/[^/\s]+|[A-Z]:\\Users\\[^\\\s]+)")


def feat(fid: str, status: str, detail: str = "") -> dict:
    return {"id": fid, "status": status if status in STATUSES else "unknown", "detail": detail}


def scrub(text: str) -> str:
    """Defensa en profundidad antes de exportar: quita rutas de usuario y cosas con pinta de clave."""
    return _SECRETISH.sub("[oculto]", _HOME.sub("<usuario>", str(text)))


def _version(name: str) -> str | None:
    try:
        return md.version(name)
    except Exception:                                              # noqa: BLE001
        return None


def webview_runtime(system: str, winreg=None, guilib=None) -> dict:
    """Motor web que usará pywebview, SIN suponer: macOS→WKWebView solo si `guilib` lo dice (`cocoa`); Windows→WebView2 si el
    registro tiene el runtime. Lo que no se pueda saber queda `unknown`."""
    if system == "Windows":
        if winreg is None:
            try:
                winreg = importlib.import_module("winreg")
            except Exception:                                      # noqa: BLE001
                return {"engine": "unknown", "version": None, "source": "winreg_no_disponible"}
        for hive, sub in ((winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_GUID}"),
                          (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_GUID}"),
                          (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_GUID}")):
            try:
                with winreg.OpenKey(hive, sub) as k:
                    v = winreg.QueryValueEx(k, "pv")[0]
                if v and v != "0.0.0.0":  # nosec B104 (no es un bind de red: "0.0.0.0" es el valor de versión centinela que deja el registro de EdgeUpdate)
                    return {"engine": "WebView2", "version": str(v), "source": "registro"}
            except Exception:                                      # noqa: BLE001
                continue
        return {"engine": "WebView2", "version": None, "source": "runtime_no_encontrado"}
    if system == "Darwin":
        return {"engine": "WKWebView" if guilib == "cocoa" else "unknown", "version": None, "source": "guilib" if guilib else "sin_ventana"}
    return {"engine": "unknown", "version": None, "source": "plataforma_sin_soporte_declarado"}


def backend_features(system: str, *, find_spec=importlib.util.find_spec, secrets_mode=None, providers=None) -> list[dict]:
    out = []
    try:
        out.append(feat("pywebview", "available" if find_spec("webview") else "unsupported", _version("pywebview") or ""))
    except Exception:                                              # noqa: BLE001
        out.append(feat("pywebview", "unknown"))
    if secrets_mode is None:
        try:
            from app.security import secrets_store
            secrets_mode = secrets_store.protection().get("mode")
        except Exception:                                          # noqa: BLE001
            secrets_mode = None
    out.append(feat("secrets_keyring", {"keyring": "available", "mixed": "available", "file": "unsupported"}.get(secrets_mode or "", "unknown"),
                    f"modo={secrets_mode}" if secrets_mode else ""))
    if providers is None:
        try:
            from app.core import power_policy as pp
            providers = pp.detect_providers()
        except Exception:                                          # noqa: BLE001
            providers = {}
    out.append(feat("power_sensors", "available" if any(providers.values()) else ("unsupported" if providers else "unknown"),
                    ",".join(k for k, v in providers.items() if v)))
    out.append(feat("power_events_native", "unknown", "el shell de escritorio los envía por POST /api/diagnostics/power; no verificado en SO real"))
    return out


def build(*, app_version: str = "", system: str | None = None, guilib=None, winreg=None, features=None, **kw) -> dict:
    system = system or platform.system()
    rt = webview_runtime(system, winreg=winreg, guilib=guilib)
    rep = {
        "schema": SCHEMA,
        "app": {"version": str(app_version or "")},
        "runtime": {"os": system, "os_release": platform.release(), "machine": platform.machine(), "python": platform.python_version(),
                    "implementation": platform.python_implementation(), "frozen": bool(getattr(sys, "frozen", False)),
                    "pywebview": _version("pywebview")},
        "renderer": rt,
        "features": features if features is not None else backend_features(system, **kw),
        "validated": {"real_os": False, "note": "Informe de detección. No prueba soporte: la campaña nativa (docs/pmn/CAMPANA-nativa.md) está sin ejecutar."},
    }
    return rep


def to_text(rep: dict, frontend: dict | None = None) -> str:
    """Texto exportable (saneado) con la parte del servidor y, si llega, la del navegador/webview."""
    L = [f"Andromeda compat v{rep.get('schema')} · app {rep.get('app', {}).get('version', '')}",
         "runtime: " + ", ".join(f"{k}={v}" for k, v in rep.get("runtime", {}).items()),
         "renderer: " + ", ".join(f"{k}={v}" for k, v in rep.get("renderer", {}).items())]
    L += [f"[{f['status']}] {f['id']} {f.get('detail', '')}".rstrip() for f in rep.get("features", [])]
    if frontend:
        L.append("frontend: " + ", ".join(f"{k}={v}" for k, v in (frontend.get("renderer") or {}).items()))
        L.append("layout: " + ", ".join(f"{k}={v}" for k, v in (frontend.get("layout") or {}).items()))
        L += [f"[{f.get('status')}] {f.get('id')}" for f in frontend.get("features", []) if isinstance(f, dict)]
    L.append("real_os_validated=" + str(rep.get("validated", {}).get("real_os")))
    return scrub("\n".join(L))
