"""selftest_v10.py — QA-03: flujos de funciones posteriores (importador MCP, estado de interfaz, copias, plugins, KV,
CLI y trazas). Cada flujo comprueba el RESULTADO REAL (el archivo en disco, el estado guardado), no solo el HTTP, y
usa datos con la marca `zzselftest` que borra al terminar, también si falla a mitad."""
from __future__ import annotations

import json
from pathlib import Path

from app.diagnostics.selftest_features import Trace, Z, call
from app.diagnostics.selftest_steps import Ctx


async def importador(x: Ctx) -> Trace:
    from app.mcp import imported
    t = Trace()
    nombre = f"{Z}-imp"
    sid = imported.slug("claude", nombre)
    try:
        c, d = await call(x, "POST", "/api/mcp/imported",
                          {"source": "claude", "servers": {nombre: {"command": "echo", "args": ["zzselftest"]}}})
        t.add("importar", c)
        guardado = imported.load()["servers"].get(sid)
        t.check("queda en disco y SIN aprobar", bool(guardado) and not guardado.get("approved"))
        c, d = await call(x, "GET", "/api/mcp/imported")
        t.add("listar", c)
        t.check("aparece en la lista", sid in json.dumps(d))
    finally:
        await call(x, "DELETE", f"/api/mcp/imported/{sid}")
    t.check("borrado del disco", sid not in imported.load()["servers"])
    return t


async def estado_interfaz(x: Ctx) -> Trace:
    from app.platform_support import paths
    t = Trace()
    k = f"{Z}_v10"
    try:
        t.add("guardar", (await call(x, "PUT", f"/api/uistate/{k}", {"value": "zz-1"}))[0])
        f = paths.data_dir() / "ui_state.json"
        t.check("escrito en ui_state.json", f.exists() and k in f.read_text(encoding="utf-8"))
    finally:
        t.add("borrar", (await call(x, "DELETE", f"/api/uistate/{k}"))[0])
    f = paths.data_dir() / "ui_state.json"
    t.check("ya no está en disco", not f.exists() or k not in f.read_text(encoding="utf-8"))
    return t


async def copias(x: Ctx) -> Trace:
    """Crear una copia, comprobar que el archivo existe y se puede inspeccionar, y borrarla."""
    t = Trace()
    c, d = await call(x, "POST", "/api/backup/export", {}, timeout=180)
    if c == 401:
        t.parts.append("sesión con contraseña: la copia pide reautenticarse (correcto), no se prueba más")
        return t
    if not t.add("crear copia", c) or not isinstance(d, dict) or not d.get("path"):
        return t
    p = Path(d["path"])
    try:
        t.check("el archivo existe y no está vacío", p.is_file() and p.stat().st_size > 0)
        c, d2 = await call(x, "POST", "/api/backup/inspect", {"name": p.name})
        t.add("inspeccionar", c)
        t.check("la inspección ve el manifiesto", isinstance(d2, dict) and bool(d2) and "error" not in d2)
        c, d3 = await call(x, "GET", "/api/backup/list")
        t.check("aparece en la lista", c == 200 and p.name in json.dumps(d3))
    finally:
        if p.name.startswith("andromeda-backup") and p.is_file():
            p.unlink()
    t.check("copia de prueba borrada", not p.exists())
    return t


async def plugins_kv_cli(x: Ctx) -> Trace:
    t = Trace()
    c, d = await call(x, "GET", "/api/plugins")
    t.add("plugins: listar", c)
    t.check("plugins: la lista es una lista", isinstance(d, (list, dict)))
    t.add("plugins: directorio", (await call(x, "GET", "/api/plugins/directory"))[0])
    if x.active:                                            # sin modelo activo no hay presupuesto KV que pedir
        c, d = await call(x, "GET", "/api/models/kv", params={"model": x.active})
        if t.add("KV: presupuesto del modelo activo", c, ok=(200, 404, 503)) and c == 200:
            t.check("KV: trae contexto que cabe", isinstance(d, dict) and bool(d))
    else:
        t.parts.append("KV: sin modelo activo")
    t.add("CLI: catálogo", (await call(x, "GET", "/api/mcp/cli"))[0])
    return t


async def trazas(x: Ctx) -> Trace:
    t = Trace()
    c, d = await call(x, "GET", "/api/traces/export", params={"limit": 20})
    if t.add("exportar", c, ok=(200, 404)) and c == 200:
        t.check("exportación saneada", isinstance(d, dict) and d.get("sanitized") is True and d.get("content_included") is False)
    return t


CATALOGO = [
    ("Ecosistema", "Importador MCP: importar sin aprobar, ver en disco y borrar", importador, False),
    ("Ajustes", "Estado de interfaz: guardar, verlo en ui_state.json y borrarlo", estado_interfaz, False),
    ("Copias", "Crear copia, comprobar el archivo, inspeccionarla y borrarla", copias, True),
    ("Ecosistema", "Plugins, estado KV y catálogo de CLI", plugins_kv_cli, False),
    ("Observabilidad", "Exportación saneada de trazas", trazas, False),
]


async def todo(x: Ctx) -> None:
    run = x.run
    for grupo, nombre, fn, solo_completa in CATALOGO:
        if solo_completa and run.scope != "completa":
            continue
        run.total_est += 1

        async def f(fn=fn):
            return (await fn(x)).result()
        await run.step(grupo, nombre, f, timeout=240)
