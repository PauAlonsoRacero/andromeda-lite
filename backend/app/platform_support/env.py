"""core/envutil.py — entorno MÍNIMO para cualquier subproceso (P51 · S4, S10).

Ningún subproceso hereda `os.environ` completo (claves de API, tokens, la del propio Andromeda…). Solo pasan las
variables base del sistema y lo que el llamador pida explícitamente. Las variables marcadas `deny` en los ajustes de
seguridad (P48 · credentials.env_vars) nunca pasan, aunque se pidan.

`ANDROMEDA_SUBPROCESS_ENV_SCRUB=0` desactiva el filtrado (solo para depurar; no se recomienda).
"""
from __future__ import annotations

import os
import re

BASE = ("PATH", "HOME", "USERPROFILE", "LANG", "LC_ALL", "LC_CTYPE", "TEMP", "TMP", "TMPDIR", "SYSTEMROOT", "SYSTEMDRIVE",
        "WINDIR", "COMSPEC", "PATHEXT", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
        "HOMEDRIVE", "HOMEPATH", "USER", "LOGNAME", "SHELL", "TERM")
NET = ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE",
       "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS")
# Lo que necesita un programa con ventana para encontrar la sesión de escritorio (Linux) y el cliente de contenedores su demonio.
DESKTOP = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "XDG_SESSION_TYPE",
           "XDG_CURRENT_DESKTOP", "XDG_DATA_DIRS", "XDG_CONFIG_DIRS", "XDG_CONFIG_HOME", "XDG_DATA_HOME")
CONTAINER = ("DOCKER_HOST", "DOCKER_CONFIG", "DOCKER_CONTEXT", "DOCKER_CERT_PATH", "DOCKER_TLS_VERIFY", "CONTAINER_HOST", "XDG_RUNTIME_DIR")
SENSITIVE = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|PRIVATE|SESSION|COOKIE|AUTH)", re.I)


def _denied() -> set[str]:
    try:
        from app.platform_support import security_settings
        return {e["name"].upper() for e in security_settings.load().settings["credentials"]["env_vars"] if e.get("mode") == "deny"}
    except Exception:                                   # noqa: BLE001
        return set()


def build_child_env(purpose: str, allow: tuple | list = (), extra: dict | None = None, *, network: bool = False,
                    source: dict | None = None) -> dict[str, str]:
    """Entorno para un subproceso. `allow`: nombres adicionales del entorno del padre; `extra`: valores fijados por el
    llamador (ganan). `network`: añade proxy y certificados corporativos."""
    src = os.environ if source is None else source
    if os.environ.get("ANDROMEDA_SUBPROCESS_ENV_SCRUB", "1") == "0":
        env = dict(src)
    else:
        keep = {k.upper() for k in (*BASE, *(NET if network else ()), *allow)}
        env = {k: v for k, v in src.items() if k.upper() in keep}
    for k in _denied():
        env.pop(k, None)
        for kk in [x for x in env if x.upper() == k]:
            env.pop(kk, None)
    if os.name == "nt":
        env.setdefault("PYTHONUTF8", "1")               # la salida de los hijos se lee como UTF-8; Python en Windows escribiría en cp1252
    env.update({k: str(v) for k, v in (extra or {}).items()})
    return env


def sensitive_in_environment(source: dict | None = None) -> list[str]:
    """Nombres (nunca valores) de variables con pinta de secreto en el entorno de Andromeda (para `andromeda doctor`)."""
    src = os.environ if source is None else source
    return sorted(k for k in src if SENSITIVE.search(k) and k not in ("ANDROMEDA_SESSION_TOKEN",))
