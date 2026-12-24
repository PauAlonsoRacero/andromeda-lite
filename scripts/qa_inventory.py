#!/usr/bin/env python3
"""QA-01 (Plan Maestro v10): inventario vivo de rutas, WebSockets, comandos slash, componentes y ajustes.

El manifiesto `tests/manifests/inventario.json` declara cada elemento con un estado:
  - cubierta    → con "prueba" (nodeid de pytest) que la ejecuta de verdad
  - exenta      → con "motivo"
  - sin_revisar → aún nadie lo ha mirado
Reglas (las comprueba tests/test_v10_qa01_inventario.py):
  1. Todo elemento existente está declarado y no hay declarados que ya no existan.
  2. El número de «sin_revisar» no supera `techo_sin_revisar` (ratchet: solo puede bajar).
  3. Una ruta «cubierta» apunta a un archivo y función de prueba que existen; con --verify, además, se ha llamado de verdad
     en la batería (registro de tests/_rutas_llamadas.py).

Uso:
  python scripts/qa_inventory.py --check                      # compara el código con el manifiesto
  python scripts/qa_inventory.py --update [--called rutas.json]  # añade lo nuevo como sin_revisar; con --called marca cubiertas
  python scripts/qa_inventory.py --verify --called rutas.json # falla si una «cubierta» no se llamó
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
MANIFIESTO = RAIZ / "tests" / "manifests" / "inventario.json"
CATEGORIAS = ("rutas_http", "websockets", "comandos_slash", "componentes", "ajustes")


def _inventario_base():
    spec = importlib.util.spec_from_file_location("baseline_inventory", RAIZ / "docs" / "dev" / "baseline_inventory.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def actual() -> dict[str, list[str]]:
    os.environ.setdefault("ANDROMEDA_ENVIRONMENT", "test")
    os.environ.setdefault("ANDROMEDA_DATA_DIR", tempfile.mkdtemp(prefix="andromeda-qa01-"))
    b = _inventario_base()
    r = b.rutas()
    f = b.frontend()
    return {"rutas_http": r["http"], "websockets": r["websocket"], "comandos_slash": sorted(b.comandos_slash()),
            "componentes": f["componentes_jsx"], "ajustes": f["ajustes_persisted"]}


def _exencion(ruta: str) -> str | None:
    sys.path.insert(0, str(RAIZ / "backend"))
    from app.observability.selftest_coverage import omitida
    metodo, _, path = ruta.partition(" ")
    if path in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"):
        return "documentación de la API: solo existe en desarrollo (SEC-06)"
    if path in ("/", "/{path:path}"):
        return "sirve la interfaz (index.html): cubierta por las pruebas de SEC-06 y de la CLI"
    return omitida(path)


def comparar(inv: dict, man: dict) -> list[str]:
    """Errores del manifiesto frente al inventario real (lista vacía = todo en orden)."""
    errores: list[str] = []
    for cat in CATEGORIAS:
        declarados = man.get(cat, {})
        reales = set(inv.get(cat, []))
        for x in sorted(reales - set(declarados)):
            errores.append(f"{cat}: «{x}» es nuevo y no está declarado en {MANIFIESTO.relative_to(RAIZ)}")
        for x in sorted(set(declarados) - reales):
            errores.append(f"{cat}: «{x}» está declarado pero ya no existe")
        for x, e in declarados.items():
            estado = e.get("estado")
            if estado not in ("cubierta", "exenta", "sin_revisar"):
                errores.append(f"{cat}: «{x}» tiene un estado desconocido: {estado}")
            elif estado == "cubierta" and not _prueba_existe(e.get("prueba", "")):
                errores.append(f"{cat}: «{x}» dice estar cubierta por «{e.get('prueba')}», que no existe")
            elif estado == "exenta" and not e.get("motivo"):
                errores.append(f"{cat}: «{x}» está exenta sin motivo")
    sin = sum(1 for cat in CATEGORIAS for e in man.get(cat, {}).values() if e.get("estado") == "sin_revisar")
    techo = man.get("techo_sin_revisar", 0)
    if sin > techo:
        errores.append(f"hay {sin} elementos «sin_revisar» y el techo es {techo}: el contador solo puede bajar")
    return errores


def _prueba_existe(nodeid: str) -> bool:
    """`tests/x.py::test_y[param]` o `tests/x.py::Clase::test_y`: el archivo existe y define esa función."""
    archivo, _, resto = (nodeid or "").partition("::")
    ruta = RAIZ / archivo
    nombre = resto.split("::")[-1].split("[")[0]
    if not archivo or not nombre or not ruta.is_file():
        return False
    return re.search(rf"def {re.escape(nombre)}\b", ruta.read_text(encoding="utf-8")) is not None


def actualizar(inv: dict, man: dict, llamadas: dict | None) -> dict:
    nuevo = {"techo_sin_revisar": 0}
    for cat in CATEGORIAS:
        previo = man.get(cat, {})
        nuevo[cat] = {}
        for x in inv.get(cat, []):
            e = dict(previo.get(x) or {"estado": "sin_revisar"})
            if cat == "rutas_http":
                if llamadas and x in llamadas and e["estado"] != "exenta":
                    e = {"estado": "cubierta", "prueba": llamadas[x]}
                elif e["estado"] == "sin_revisar" and (m := _exencion(x)):
                    e = {"estado": "exenta", "motivo": m}
            nuevo[cat][x] = e
    sin = sum(1 for cat in CATEGORIAS for e in nuevo[cat].values() if e.get("estado") == "sin_revisar")
    # Ratchet: el techo baja con lo revisado y NUNCA sube. Lo nuevo entra como «sin_revisar» y --check falla hasta que alguien
    # lo clasifique (cubierta con su prueba, o exenta con motivo).
    previo = man.get("techo_sin_revisar")
    nuevo["techo_sin_revisar"] = sin if previo is None else min(sin, previo)
    return nuevo


def verificar(man: dict, llamadas: dict) -> list[str]:
    return [f"rutas_http: «{x}» está «cubierta» pero no se llamó en la batería"
            for x, e in man.get("rutas_http", {}).items() if e.get("estado") == "cubierta" and x not in llamadas]


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--update", action="store_true")
    g.add_argument("--verify", action="store_true")
    p.add_argument("--called", type=Path)
    a = p.parse_args(argv)
    man = json.loads(MANIFIESTO.read_text(encoding="utf-8")) if MANIFIESTO.exists() else {}
    llamadas = json.loads(a.called.read_text(encoding="utf-8")) if a.called else None
    if a.verify:
        if llamadas is None:
            p.error("--verify necesita --called")
        errores = verificar(man, llamadas)
    elif a.update:
        nuevo = actualizar(actual(), man, llamadas)
        MANIFIESTO.parent.mkdir(parents=True, exist_ok=True)
        MANIFIESTO.write_text(json.dumps(nuevo, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        resumen = {c: {s: sum(1 for e in nuevo[c].values() if e["estado"] == s) for s in ("cubierta", "exenta", "sin_revisar")}
                   for c in CATEGORIAS}
        print(json.dumps(resumen, ensure_ascii=False))
        return 0
    else:
        errores = comparar(actual(), man)
    for e in errores:
        print(e, file=sys.stderr)
    print("inventario OK" if not errores else f"{len(errores)} problemas")
    return 1 if errores else 0


if __name__ == "__main__":
    sys.exit(main())
