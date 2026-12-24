"""browser/delegated.py — NEW-38: navegador delegado con PERFIL DEDICADO POR SITIO (nunca el perfil personal).

Sobre lo existente: el navegador del agente es el MCP de Playwright; `browser/handoff.py` (NEW-15) decide cesiones y
`browser/policy.py` lo que puede abrir el visor. Esto añade:

  · Concesiones por sitio (origen https): modo `read` (leer) o `act` (actuar), con caducidad. Cada sitio tiene su carpeta de
    perfil propia en el directorio de datos (`browser_profiles/<sitio>`): la persona inicia sesión UNA vez en ese perfil, que
    no es su navegador personal ni comparte cookies con él ni con otros sitios.
  · Sesión delegada: `start(site)` abre UNA sesión para un sitio (caduca a `SESSION_TTL`); el MCP de Playwright arranca con
    `--user-data-dir <perfil del sitio>` y `--allowed-origins <sitio>` (`launch_args`, aplicado en mcp/manager). `end()` cierra
    al terminar. Sin sesión delegada el navegador del agente funciona como antes (este módulo no interviene).
  · `gate`: con sesión, navegar fuera del sitio se bloquea; las acciones con efecto exigen modo `act` y que la página actual
    sea del sitio; `browser_evaluate`/`browser_run_code`/`browser_network_requests` se bloquean (podrían leer cookies o
    cabeceras: las cookies quedan fuera del contexto del modelo). Las acciones con efecto siguen pidiendo aprobación por el
    guardarraíl de MCP, y su contexto de aprobación lleva el sitio y el ORIGEN REAL de la página (`approval_context`): una
    aprobación no vale para otro destino.
  · Cerrar sesión (`revoke`): borra la concesión y la carpeta de perfil (cookies incluidas) y termina la sesión si era la suya.
Límite honesto: el origen actual sale de `browser_navigate` y de la línea «Page URL:» de los resultados (heurístico); la
barrera fuerte es `--allowed-origins` del propio navegador (no verificado aquí con un navegador real).
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import shutil
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from app.browser.handoff import EFFECT_TOOLS, _origin
from app.browser.policy import _BLOCKED_NAMES, _BLOCKED_SUFFIXES

MODES = ("read", "act")
SESSION_TTL = 2 * 3600.0
GRANT_TTL_DAYS = 30
SECRET_TOOLS = {"browser_evaluate", "browser_run_code", "browser_network_requests"}


class DelegatedError(Exception):
    def __init__(self, key: str):
        self.key = key
        super().__init__(key)


def site_of(url: str) -> str:
    """Origen https normalizado de un sitio público; DelegatedError si no vale."""
    try:
        u = urlsplit(str(url or "").strip() if "://" in str(url or "") else "https://" + str(url or "").strip())
        host = (u.hostname or "").lower()
        port = u.port
    except ValueError:
        raise DelegatedError("err.dlg_bad_site") from None
    if u.scheme != "https" or not host or u.username or u.password:
        raise DelegatedError("err.dlg_bad_site")
    if host in _BLOCKED_NAMES or host.endswith(_BLOCKED_SUFFIXES) or "." not in host:
        raise DelegatedError("err.dlg_bad_site")
    try:
        ipaddress.ip_address(host.strip("[]"))
        raise DelegatedError("err.dlg_bad_site")                     # IP literal: no es un «sitio» con sesión
    except ValueError:
        pass
    return f"https://{host}" + (f":{port}" if port and port != 443 else "")


class Delegated:
    def __init__(self, data_dir: Path | str, clock=time.time):
        self.dir = Path(data_dir)
        self.path = self.dir / "browser_delegated.json"
        self.profiles = self.dir / "browser_profiles"
        self.clock = clock
        self._lock = threading.RLock()
        self.current = ""                                             # origen real de la página (en memoria)

    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        d = d if isinstance(d, dict) else {}
        return {"sites": dict(d.get("sites") or {}), "session": d.get("session")}

    def _save(self, d: dict) -> None:
        from app.platform_support.fsutil import atomic_write_json
        self.dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.path, d, ensure_ascii=False, indent=1)

    def profile_dir(self, site: str) -> Path:
        slug = re.sub(r"[^a-z0-9.-]", "_", site.split("://", 1)[-1])[:60]
        return self.profiles / f"{slug}-{hashlib.sha256(site.encode()).hexdigest()[:8]}"

    def _session(self, d: dict) -> dict | None:
        s = d.get("session")
        if s and self.clock() > s["expires_at"]:
            d["session"] = None
            self.current = ""
            self._save(d)
            return None
        return s

    # ── la persona (interfaz) ────────────────────────────────────────────────────────────────────
    def public(self) -> dict:
        with self._lock:
            d = self._load()
            s = self._session(d)
            now = self.clock()
            return {"sites": [{"site": k, "mode": v["mode"], "expires_at": v["expires_at"], "expired": now > v["expires_at"]}
                              for k, v in sorted(d["sites"].items())],
                    "session": {"site": s["site"], "expires_at": s["expires_at"]} if s else None}

    def grant(self, site: str, mode: str, days: int = GRANT_TTL_DAYS) -> dict:
        if mode not in MODES:
            raise DelegatedError("err.invalid_request")
        site = site_of(site)
        with self._lock:
            d = self._load()
            d["sites"][site] = {"mode": mode, "granted_at": round(self.clock(), 3),
                                "expires_at": round(self.clock() + max(1, min(int(days), 365)) * 86400, 3)}
            self.profile_dir(site).mkdir(parents=True, exist_ok=True)
            self._save(d)
        return self.public()

    def revoke(self, site: str) -> dict:
        """Cerrar sesión en el sitio: concesión fuera, perfil (cookies) borrado, sesión delegada terminada si era suya."""
        site = site_of(site)
        with self._lock:
            d = self._load()
            d["sites"].pop(site, None)
            if (d.get("session") or {}).get("site") == site:
                d["session"], self.current = None, ""
            shutil.rmtree(self.profile_dir(site), ignore_errors=True)
            self._save(d)
        return self.public()

    def start(self, site: str) -> dict:
        site = site_of(site)
        with self._lock:
            d = self._load()
            g = d["sites"].get(site)
            if not g:
                raise DelegatedError("err.dlg_not_granted")
            if self.clock() > g["expires_at"]:
                raise DelegatedError("err.dlg_expired")
            d["session"] = {"site": site, "started_at": round(self.clock(), 3), "expires_at": round(self.clock() + SESSION_TTL, 3)}
            self.current = ""
            self._save(d)
        return self.public()

    def end(self) -> dict:
        with self._lock:
            d = self._load()
            d["session"], self.current = None, ""
            self._save(d)
        return self.public()

    # ── el navegador del agente ──────────────────────────────────────────────────────────────────
    def launch_args(self) -> list[str]:
        with self._lock:
            s = self._session(self._load())
            if not s:
                return []
            prof = self.profile_dir(s["site"])
            prof.mkdir(parents=True, exist_ok=True)
            return ["--user-data-dir", str(prof), "--allowed-origins", s["site"]]

    def gate(self, tool: str, args: dict | None) -> str | None:
        """None si puede pasar; si no, el motivo (texto para el modelo). Sin sesión delegada: no interviene."""
        base = str(tool).split("__")[-1]
        with self._lock:
            d = self._load()
            if d.get("session") and self._session(d) is None:
                return "la sesión delegada del navegador caducó: pide a la persona que la abra de nuevo"
            s = d.get("session")
            if not s:
                return None
            g = d["sites"].get(s["site"])
            if not g or self.clock() > g["expires_at"]:
                return "el sitio ya no está autorizado (sesión cerrada o caducada)"
            if base in SECRET_TOOLS:
                return "en una sesión delegada no se ejecuta código ni se leen peticiones de red (cookies fuera del contexto)"
            if base == "browser_navigate":
                destino = _origin(str((args or {}).get("url") or ""))
                if destino != s["site"]:
                    return f"sitio no autorizado en esta sesión delegada: {destino or 'desconocido'}"
                return None
            if base in EFFECT_TOOLS:
                if g["mode"] != "act":
                    return f"{s['site']} está autorizado solo para leer"
                if self.current and self.current != s["site"]:
                    return f"la página actual ({self.current}) no es el sitio autorizado"
            return None

    def observe(self, tool: str, args: dict | None, ok: bool, text: str = "") -> None:
        base = str(tool).split("__")[-1]
        m = re.search(r"Page URL:\s*(\S+)", str(text or ""))
        with self._lock:
            if m:
                self.current = _origin(m.group(1))
            elif ok and base == "browser_navigate":
                self.current = _origin(str((args or {}).get("url") or ""))

    def risk_for(self, tool: str, risk: str) -> str:
        """Con sesión delegada, una acción con efecto en un servicio con la sesión de la persona SIEMPRE pide aprobación
        (se eleva a «destructive», que el guardarraíl pregunta); fuera de ella no cambia nada."""
        if str(tool).split("__")[-1] in EFFECT_TOOLS and risk in ("read", "write_new", "modify", "network"):
            with self._lock:
                if self._session(self._load()):
                    return "destructive"
        return risk

    def approval_context(self) -> dict:
        with self._lock:
            s = self._session(self._load())
            return {"site": s["site"], "page": self.current or s["site"]} if s else {}


_DLG: Delegated | None = None


def delegated() -> Delegated:
    global _DLG
    if _DLG is None:
        from app.platform_support import paths
        _DLG = Delegated(paths.data_dir())
    return _DLG
