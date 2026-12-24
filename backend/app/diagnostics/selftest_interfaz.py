"""selftest_interfaz.py — «Prueba»: fluidez del servidor y estimaciones del selector de modelos (1.2, ronda 6).

Cada paso devuelve OK / WARN / SKIP. No escribe datos del usuario; el único paso que genera texto usa ~64 tokens del modelo activo.

  1. Bucle libre al abrir Ajustes: lanza, uno a uno, los endpoints que la pantalla de Configuración pide y mide, con un «latido» a
     /api/health/instance cada 25 ms, cuánto se queda parado el servidor. Un `import` o un subproceso dentro de un handler `async`
     congela TODAS las peticiones (en el registro de Pau: 0,8 s de bucle bloqueado y cuatro peticiones de 1,4 s).
     Es concluyente en una app recién arrancada: la primera llamada paga imports que las siguientes ya tienen hechos.
  2. Estimaciones del selector de modelos frente a lo medido: para el modelo activo compara «velocidad (tok/s)» y «VRAM» del catálogo con
     lo que Ollama mide ahora (eval_count/eval_duration y size_vram de /api/ps). Dice cuántas veces se equivoca la estimación en ESTE equipo.
  3. «Margen libre» frente al límite real: la memoria que la app cree tener (vram_total) frente a la que ve el sistema.

Integración (dos líneas en selftest_flow.py): `from app.observability.selftest_interfaz import interfaz` y, justo después de
`await escala(x)`, `await interfaz(x)`.
NO verificado en macOS ni con Ollama real: se escribió en Linux con un servidor simulado.
"""
from __future__ import annotations

import asyncio
import contextlib
import time

from app.diagnostics.selftest import OK, WARN, Skip
from app.diagnostics.selftest_steps import Ctx

GROUP = "Fluidez y estimaciones"
ENDPOINTS_AJUSTES = ("/api/voice/model", "/api/voice/tts", "/api/settings/searxng", "/api/alerts", "/api/security/overview")
LATIDO_S = 0.025
BLOQUEO_WARN_S = 0.30          # un hueco de más de 300 ms entre latidos = el bucle estuvo parado
TOL_ESTIMACION = 0.5           # la estimación «acierta» si está dentro de ±50 % de lo medido


# ── 1. Bucle libre ─────────────────────────────────────────────────────────────────────────────────
async def _latidos(x: Ctx, parar: asyncio.Event, huecos: list[float]) -> None:
    ultimo = time.perf_counter()
    while not parar.is_set():
        await x.c.get("/api/health/instance")
        ahora = time.perf_counter()
        huecos.append(ahora - ultimo)
        ultimo = ahora
        await asyncio.sleep(LATIDO_S)


async def _bucle_libre(x: Ctx) -> dict:
    filas, malos = [], []
    for ruta in ENDPOINTS_AJUSTES:
        parar, huecos = asyncio.Event(), []
        tarea = asyncio.create_task(_latidos(x, parar, huecos))
        await asyncio.sleep(LATIDO_S * 3)
        t0 = time.perf_counter()
        r = await x.c.get(ruta)
        dur = time.perf_counter() - t0
        await asyncio.sleep(LATIDO_S * 2)
        parar.set()
        with contextlib.suppress(Exception):
            await tarea
        peor = max(huecos) if huecos else 0.0
        filas.append({"ruta": ruta, "status": r.status_code, "ms": round(dur * 1000), "hueco_max_ms": round(peor * 1000)})
        if peor > BLOQUEO_WARN_S:
            malos.append(f"{ruta}: servidor parado {peor * 1000:.0f} ms")
    return {"status": WARN if malos else OK, "endpoints": filas,
            "detail": ("; ".join(malos) + " (un import o un subproceso síncrono dentro de un handler async)") if malos else
                      f"ningún endpoint de Ajustes deja el servidor parado más de {int(BLOQUEO_WARN_S * 1000)} ms"}


# ── 2. Estimaciones frente a lo medido ─────────────────────────────────────────────────────────────
async def _estimaciones(x: Ctx) -> dict:
    if not x.ollama_ok or not x.active:
        raise Skip("hace falta un LLM activo")
    r = await x.c.get("/api/models/catalog")
    if r.status_code != 200:
        raise Skip(f"/api/models/catalog respondió {r.status_code}")
    cat = {m.get("name"): m for m in (r.json().get("models") or [])}
    ficha = cat.get(x.active) or next((m for n, m in cat.items() if n and n.split(":")[0] == x.active.split(":")[0]
                                       and n.split(":")[-1] == x.active.split(":")[-1]), None)
    if not ficha:
        raise Skip(f"«{x.active}» no está en el catálogo curado (sin estimación que comparar)")
    ps = (await x.ollama("GET", "/api/ps", timeout=5)).json().get("models") or []
    cargado = next((m for m in ps if m.get("name") == x.active), None)
    if not cargado:
        from app.providers import single_model as sm
        await sm.ensure(x.base, x.active)
        ps = (await x.ollama("GET", "/api/ps", timeout=5)).json().get("models") or []
        cargado = next((m for m in ps if m.get("name") == x.active), None)
    if not cargado:
        raise Skip("no se pudo cargar el modelo activo")
    ctx = cargado.get("context_length")
    opciones = {"num_predict": 64, "temperature": 0}
    if ctx:
        opciones["num_ctx"] = int(ctx)                                  # mismo contexto: no fuerza una recarga
    g = await x.ollama("POST", "/api/generate", timeout=240, json={
        "model": x.active, "stream": False, "keep_alive": "30m", "options": opciones,
        "prompt": "Cuenta de uno a cuarenta separando con comas."})
    j = g.json()
    n, dur = j.get("eval_count") or 0, j.get("eval_duration") or 0
    medida_tps = (n / (dur / 1e9)) if n and dur else 0.0
    real_gb = (cargado.get("size_vram") or cargado.get("size") or 0) / 1e9
    est_tps, est_gb = ficha.get("est_tokens_per_sec"), ficha.get("vram_estimated_gb")
    notas, datos = [], {"modelo": x.active, "contexto": ctx, "medido_tps": round(medida_tps, 1), "estimado_tps": est_tps,
                        "medido_gb": round(real_gb, 1), "estimado_gb": est_gb, "margen_catalogo_gb": ficha.get("vram_headroom_gb"),
                        "etiqueta": ficha.get("speed_label")}
    if est_tps and medida_tps:
        ratio = est_tps / medida_tps
        datos["ratio_velocidad"] = round(ratio, 2)
        if abs(ratio - 1) > TOL_ESTIMACION:
            notas.append(f"velocidad: el catálogo dice ~{est_tps} tok/s y este equipo da {medida_tps:.1f} ({ratio:.1f}×)")
    elif not est_tps:
        notas.append("el catálogo no estima velocidad en este equipo (no reconoce la GPU/CPU por nombre)")
    if est_gb and real_gb:
        ratio_m = est_gb / real_gb
        datos["ratio_memoria"] = round(ratio_m, 2)
        if abs(ratio_m - 1) > TOL_ESTIMACION:
            notas.append(f"memoria: el catálogo estima {est_gb} GB y Ollama tiene cargados {real_gb:.1f} GB con {ctx} de contexto")
    return {"status": WARN if notas else OK, **datos,
            "detail": " · ".join(notas) if notas else
                      f"estimaciones dentro de ±{int(TOL_ESTIMACION * 100)} % de lo medido ({medida_tps:.1f} tok/s, {real_gb:.1f} GB)"}


# ── 3. Margen libre frente al límite real ──────────────────────────────────────────────────────────
def psutil_total_gb() -> float:
    import psutil
    return psutil.virtual_memory().total / (1024 ** 3)


async def _margen(x: Ctx) -> dict:
    r = await x.c.get("/api/models/catalog")
    if r.status_code != 200:
        raise Skip(f"/api/models/catalog respondió {r.status_code}")
    j = r.json()
    app_gb = float(j.get("user_vram_gb") or 0)
    if app_gb <= 0:
        raise Skip("la app no detecta GPU/VRAM: no hay «margen libre» que comprobar")
    notas, datos = [], {"vram_app_gb": app_gb}
    try:
        import psutil
        datos["ram_total_gb"] = round(psutil.virtual_memory().total / 1e9, 1)
        datos["ram_disponible_gb"] = round(psutil.virtual_memory().available / 1e9, 1)
    except Exception:                                                   # noqa: BLE001
        pass
    limite = None
    try:                                           # presupuesto de GPU que usa el resto de la app (M1: unified_memory.gpu_budget_gb)
        from app.providers import unified_memory as um
        if um.is_active() and datos.get("ram_total_gb"):
            limite = um.gpu_budget_gb(psutil_total_gb())
            datos["presupuesto_gpu_app_gb"] = limite
    except Exception:                                                   # noqa: BLE001
        pass
    if limite:
        datos["limite_gpu_sistema"] = round(float(limite), 1)
        if app_gb > float(limite) * 1.03:
            notas.append(f"el selector de modelos cuenta {app_gb} GB de VRAM y el presupuesto de GPU del resto de la app es {float(limite):.1f}: "
                         "dos cifras distintas para lo mismo, y «Margen libre» sobreestima")
    elif datos.get("ram_total_gb") and app_gb > datos["ram_total_gb"] * 0.80:
        notas.append(f"la app cuenta {app_gb} GB de {datos['ram_total_gb']} GB como VRAM ({app_gb / datos['ram_total_gb']:.0%}); en memoria unificada "
                     "el límite de GPU del sistema suele ser menor y hay que leerlo (ver el paso «Límite de GPU» del grupo «Memoria unificada»)")
    modelos = j.get("models") or []
    holgados = [m["name"] for m in modelos if m.get("fits_status") == "apto" and (m.get("vram_headroom_gb") or 0) > datos.get("ram_disponible_gb", 1e9)]
    if holgados:
        notas.append(f"«apto» con más margen que la memoria disponible ahora: {', '.join(holgados[:3])}")
    return {"status": WARN if notas else OK, **datos,
            "detail": " · ".join(notas) if notas else f"VRAM de la app ({app_gb} GB) coherente con el sistema"}


async def interfaz(x: Ctx) -> None:
    run = x.run
    run.total_est += 3
    await run.step(GROUP, "El servidor no se para al abrir Ajustes", lambda: _bucle_libre(x), timeout=120)
    await run.step(GROUP, "Velocidad y memoria del catálogo frente a lo medido", lambda: _estimaciones(x), timeout=300)
    await run.step(GROUP, "«Margen libre» frente al límite real", lambda: _margen(x), timeout=30)
