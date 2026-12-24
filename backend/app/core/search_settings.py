"""search_settings.py — proveedores de búsqueda web y consentimiento (§4.23-2, F80/F90/F91).

La consulta —sin conversación ni memoria— sale a los proveedores elegidos. Antes de la primera búsqueda el usuario
ve a qué servicios sale y acepta; sin consentimiento no se busca. Proveedores:
  duckduckgo  sin clave; HTML frágil; condiciones de uso sin revisar
  wikipedia   solo enciclopedia
  searxng     SOLO la instancia propia que el usuario configura
  brave       API de pago con clave del usuario (almacén local de claves)
Las instancias públicas de SearXNG ya no existen en el código.
"""
from __future__ import annotations

from app.platform_support import paths as _paths
import json
import os
import threading
import time
from pathlib import Path

PROVIDERS = {
    "duckduckgo": {"label": "DuckDuckGo", "hosts": ["html.duckduckgo.com", "lite.duckduckgo.com"], "needs_key": False,
                   "note": "Frágil: puede dejar de funcionar si cambia su HTML. No he revisado sus condiciones de uso."},
    "bing": {"label": "Bing", "hosts": ["www.bing.com"], "needs_key": False,
             "note": "Respaldo cuando DuckDuckGo te bloquea (responde 202). Raspado de HTML: frágil. Condiciones de uso sin revisar."},
    "mojeek": {"label": "Mojeek", "hosts": ["www.mojeek.com"], "needs_key": False,
               "note": "Buscador independiente con HTML sencillo. Condiciones de uso sin revisar."},
    "wikipedia": {"label": "Wikipedia", "hosts": ["wikipedia.org"], "needs_key": False, "note": "Solo preguntas enciclopédicas."},
    "searxng": {"label": "SearXNG (tu instancia)", "hosts": [], "needs_key": False,
                "note": "Requiere tu propia instancia con JSON activado en search.formats."},
    "brave": {"label": "Brave Search API", "hosts": ["api.search.brave.com"], "needs_key": True,
              "note": "De pago con crédito mensual; necesita tu clave."},
}
DEFAULT_PROVIDERS = ["duckduckgo", "wikipedia"]
BRAVE_KEY = "BRAVE_API_KEY"
_lock = threading.Lock()


def _data_dir() -> Path:
    return _paths.data_dir()


def _path() -> Path:
    return _data_dir() / "search_settings.json"


def load() -> dict:
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    prov = [p for p in d.get("providers", DEFAULT_PROVIDERS) if p in PROVIDERS]
    return {"consented": bool(d.get("consented")), "consent_ts": d.get("consent_ts"), "providers": prov,
            "searxng_url": str(d.get("searxng_url") or "").strip().rstrip("/")}


def save(state: dict) -> None:
    with _lock:
        p = _path()
        p.parent.mkdir(parents=True, exist_ok=True)
        from app.platform_support.fsutil import atomic_write_text as _awt  # CORE-04
        _awt(p, json.dumps(state, ensure_ascii=False, indent=2))


def searxng_url() -> str:
    """Instancia propia: Ajustes manda; la variable de entorno es solo respaldo."""
    return load()["searxng_url"] or (os.environ.get("ANDROMEDA_SEARXNG_URL") or "").strip().rstrip("/")


def hosts_for(providers: list[str]) -> list[str]:
    out = []
    for p in providers:
        hs = PROVIDERS[p]["hosts"] or ([searxng_url()] if p == "searxng" and searxng_url() else [])
        out += [h for h in hs if h not in out]
    return out


def disclosure(providers: list[str] | None = None) -> dict:
    prov = providers if providers is not None else load()["providers"]
    hosts = hosts_for(prov)
    destino = ", ".join(hosts) if hosts else "(ningún proveedor elegido)"
    return {"providers": prov, "hosts": hosts,
            "text": f"Tu consulta —sin tu conversación ni tu memoria— saldrá a: {destino}."}


def consented() -> bool:
    if os.environ.get("ANDROMEDA_SEARCH_CONSENT_ASSUME") == "1":        # solo pruebas / despliegues gestionados
        return True
    return load()["consented"]


def give_consent(providers: list[str], searxng: str | None = None) -> dict:
    bad = [p for p in providers if p not in PROVIDERS]
    if bad:
        raise ValueError(f"proveedor desconocido: {bad[0]}")
    if "searxng" in providers and not (searxng or load()["searxng_url"] or os.environ.get("ANDROMEDA_SEARXNG_URL")):
        raise ValueError("SearXNG necesita la dirección de tu instancia")
    if "brave" in providers:
        from app.security import secrets_store
        if not secrets_store.get(BRAVE_KEY):
            raise ValueError("Brave Search necesita tu clave de API")
    st = {"consented": True, "consent_ts": time.time(), "providers": list(providers),
          "searxng_url": (searxng if searxng is not None else load()["searxng_url"]) or ""}
    save(st)
    return st


def revoke() -> None:
    st = load()
    st["consented"] = False
    st["consent_ts"] = None
    save(st)


def enabled_engines() -> set[str]:
    """Nombres de motor internos que el usuario ha elegido (los que usa web_search)."""
    m = {"duckduckgo": {"duckduckgo-html", "duckduckgo-lite"}, "wikipedia": {"wikipedia"}, "searxng": {"searxng"}, "bing": {"bing"}, "mojeek": {"mojeek"},
         "brave": {"brave"}}
    out: set[str] = set()
    for p in load()["providers"]:
        out |= m[p]
    if os.environ.get("ANDROMEDA_SEARXNG_URL"):          # compatibilidad: la variable de entorno sigue activando SearXNG
        out.add("searxng")
    return out
