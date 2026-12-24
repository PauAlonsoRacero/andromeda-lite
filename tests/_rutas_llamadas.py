"""QA-01 (Plan Maestro v10): registro de las rutas HTTP REALMENTE llamadas durante la batería.

Se activa con la variable ANDROMEDA_QA_ROUTES_OUT=<archivo.json>. Sin ella no hace nada (cero coste). Al terminar la
sesión escribe {"METODO /plantilla": "primera prueba que la llamó"}; `scripts/qa_inventory.py --verify` lo usa para
comprobar que cada ruta declarada «cubierta» en el inventario se ha ejecutado de verdad.
"""
from __future__ import annotations

import json
import os

_SALIDA = os.environ.get("ANDROMEDA_QA_ROUTES_OUT", "").strip()
_LLAMADAS: dict[str, str] = {}
_ACTUAL = {"prueba": ""}
_PLANTILLA: dict[int, str] = {}


def _mapa():
    """id(ruta) → plantilla completa con el prefijo de include_router (los routers son globales y se reutilizan)."""
    if _PLANTILLA:
        return _PLANTILLA
    from app import create_app

    def recorrer(rutas, prefijo=""):
        for r in rutas:
            if type(r).__name__ == "_IncludedRouter":
                recorrer(r.original_router.routes, prefijo + (getattr(r.include_context, "prefix", "") or ""))
            elif hasattr(r, "path"):
                _PLANTILLA[id(r)] = prefijo + r.path
    recorrer(create_app().routes)
    return _PLANTILLA


def instalar() -> None:
    if not _SALIDA:
        return
    import fastapi.routing as fr
    original = fr.APIRoute.handle

    async def handle(self, scope, receive, send):
        try:
            clave = f"{scope.get('method', '')} {_mapa().get(id(self), self.path)}"
            _LLAMADAS.setdefault(clave, _ACTUAL["prueba"])
        except Exception:                               # noqa: BLE001 — registrar nunca rompe una prueba
            pass
        return await original(self, scope, receive, send)
    fr.APIRoute.handle = handle


def pytest_runtest_setup(item):
    _ACTUAL["prueba"] = item.nodeid


def pytest_sessionfinish(session, exitstatus):
    if _SALIDA:
        with open(_SALIDA, "w", encoding="utf-8") as f:
            json.dump(dict(sorted(_LLAMADAS.items())), f, ensure_ascii=False, indent=1)


instalar()
