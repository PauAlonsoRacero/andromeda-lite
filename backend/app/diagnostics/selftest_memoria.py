"""selftest_memoria.py — «Prueba»: memoria unificada, contexto efectivo de carga y señales de presión (1.2, ronda 3).

Qué comprueba (cada paso devuelve OK / WARN / SKIP; no rompe nada ni escribe datos del usuario):
  1. Contexto efectivo en /api/ps: carga el LLM más pequeño con num_ctx 4096, 16384 y, en la prueba completa, sin num_ctx, y anota
     tamaño, size_vram y `context_length`. Responde a: ¿Ollama informa el contexto realmente cargado? ¿cuánto crece la huella con él?
     ¿coincide `memory_profile` con lo medido?
  2. Qué mide `psutil` en macOS (`sin`/`sout`) frente a `vm_stat` (Pageouts / Swapouts) durante esas cargas. Decide si el vigilante
     de page-outs de M1 mide lo que dice medir.
  3. Límite de GPU de la app frente al que Ollama registra en ~/.ollama/logs/server.log (solo Mac con Apple Silicon).
  4. Presión de memoria: la que lee la app frente a `sysctl kern.memorystatus_vm_pressure_level` (solo Mac con Apple Silicon).
  5. Con presión normal no puede salir el aviso `swap_high` ni `memory_pressure_*` (solo Mac con Apple Silicon).
  6. El banco de modelos de la propia Prueba pide el mismo num_ctx que el chat (si no, mide huellas que el chat nunca usa).

Seguridad: sólo lee sistema y /api/ps; las cargas usan un prompt vacío y keep_alive corto. Al terminar deja cargado solo el modelo activo
(`single_model.ensure(force=True)`). NO verificado en macOS real: se escribió en Linux; los pasos de Mac se ven en el Mac de Pau.

Integración (dos líneas en selftest_flow.py): `from app.observability.selftest_memoria import memoria_unificada` y, justo
después de `await modelos(x)`, `await memoria_unificada(x)`.
"""
from __future__ import annotations

import asyncio
import inspect
import platform
import re
import subprocess
import time
from pathlib import Path

from app.diagnostics.selftest import OK, WARN, Skip
from app.diagnostics.selftest_steps import Ctx

GROUP = "Memoria unificada"
CTX_BAJO, CTX_ALTO = 4096, 16384
TOL_PROFILE = 0.10          # el perfil de memoria puede diferir un 10 % de lo medido ahora
TOL_LIMITE = 0.03           # el límite de GPU de la app puede diferir un 3 % del que registra Ollama
TOL_CONTADOR = 0.25         # psutil «coincide» con un contador de vm_stat si difiere menos de un 25 %
MIN_BYTES_ACTIVIDAD = 8 * 1024 * 1024    # por debajo de 8 MiB de movimiento no se concluye nada


def _es_mac_arm() -> bool:
    return platform.system() == "Darwin" and platform.machine() == "arm64"


# ── lecturas del sistema (sin privilegios) ─────────────────────────────────────────────────────────
def _vm_stat() -> dict:
    """Contadores acumulados de `vm_stat` en BYTES. {} si no es macOS o no responde."""
    try:
        out = subprocess.run(["/usr/bin/vm_stat"], capture_output=True, text=True, timeout=3).stdout
    except Exception:                                              # noqa: BLE001
        return {}
    m = re.search(r"page size of (\d+) bytes", out)
    page = int(m.group(1)) if m else 16384
    res: dict = {"page_size": page}
    for etiqueta in ("Pageins", "Pageouts", "Swapins", "Swapouts"):
        mm = re.search(rf'^"?{etiqueta}"?:\s+(\d+)', out, re.M)
        if mm:
            res[etiqueta] = int(mm.group(1)) * page
    return res


def _psutil_swap() -> dict:
    try:
        import psutil
        s = psutil.swap_memory()
        return {"sin": int(s.sin), "sout": int(s.sout)}
    except Exception:                                              # noqa: BLE001
        return {}


def _foto() -> dict:
    return {"t": time.time(), "vm": _vm_stat() if platform.system() == "Darwin" else {}, "ps": _psutil_swap()}


def _delta(a: dict, b: dict) -> dict:
    d: dict = {"seg": round(b["t"] - a["t"], 1)}
    for k in ("Pageins", "Pageouts", "Swapins", "Swapouts"):
        if k in a["vm"] and k in b["vm"]:
            d[k] = b["vm"][k] - a["vm"][k]
    for k in ("sin", "sout"):
        if k in a["ps"] and k in b["ps"]:
            d["psutil_" + k] = b["ps"][k] - a["ps"][k]
    return d


# ── Ollama ─────────────────────────────────────────────────────────────────────────────────────────
async def _ps(x: Ctx) -> list[dict]:
    r = await x.ollama("GET", "/api/ps", timeout=5)
    return (r.json().get("models") or []) if r.status_code == 200 else []


async def _descargar(x: Ctx, name: str) -> None:
    """Descarga `name` y espera (máx. 20 s) a que /api/ps ya no lo liste."""
    await x.ollama("POST", "/api/generate", json={"model": name, "keep_alive": 0}, timeout=20)
    for _ in range(40):
        if not any((m.get("name") or m.get("model")) == name for m in await _ps(x)):
            return
        await asyncio.sleep(0.5)


async def _cargar(x: Ctx, name: str, num_ctx: int | None) -> dict:
    """Carga `name` con ese contexto (None = sin pedirlo) y devuelve lo que /api/ps informa."""
    body: dict = {"model": name, "prompt": " ", "stream": False, "keep_alive": "2m", "options": {"num_predict": 1}}
    if num_ctx:
        body["options"]["num_ctx"] = num_ctx
    t0 = time.perf_counter()
    r = await x.ollama("POST", "/api/generate", json=body, timeout=600)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    carga_ms = round((time.perf_counter() - t0) * 1000)
    m = next((i for i in await _ps(x) if (i.get("name") or i.get("model")) == name), None)
    if not m:
        raise RuntimeError("el modelo no aparece en /api/ps tras cargarlo")
    return {"pedido": num_ctx, "bytes": int(m.get("size") or 0), "bytes_vram": int(m.get("size_vram") or 0),
            "context_length": m.get("context_length"), "digest": m.get("digest"), "carga_ms": carga_ms,
            "campos": sorted(m.keys())}


def _gb(b: int | float | None) -> float | None:
    return round(b / 1e9, 2) if b else None


# ── pasos ──────────────────────────────────────────────────────────────────────────────────────────
async def _contexto_efectivo(x: Ctx) -> dict:
    run = x.run
    if not x.llms:
        raise Skip("no hay ningún LLM instalado")
    elegido = min(x.llms, key=lambda m: m.get("size") or 1e18)
    name = elegido["name"]
    pruebas: list[int | None] = [CTX_BAJO, CTX_ALTO] + ([None] if run.scope == "completa" else [])
    filas: list[dict] = []
    antes = await asyncio.to_thread(_foto)
    try:
        for ctx in pruebas:
            await _descargar(x, name)
            filas.append(await _cargar(x, name, ctx))
    finally:
        despues = await asyncio.to_thread(_foto)
        run.extra["memoria_ventana"] = _delta(antes, despues)       # lo lee el paso de psutil frente a vm_stat
    run.extra["huella_por_contexto"] = {"modelo": name, "filas": filas}

    bajo = next((f for f in filas if f["pedido"] == CTX_BAJO), None)
    alto = next((f for f in filas if f["pedido"] == CTX_ALTO), None)
    notas: list[str] = []
    st = OK
    if bajo and alto:
        if alto["bytes"] <= bajo["bytes"]:
            st = WARN
            notas.append(f"con {CTX_ALTO} ocupa lo mismo o menos que con {CTX_BAJO}: Ollama no está aplicando num_ctx")
        pendiente = (alto["bytes"] - bajo["bytes"]) / ((CTX_ALTO - CTX_BAJO) / 1024) / 1e6      # MB por cada 1.000 tokens
        run.extra["huella_por_contexto"]["pendiente_mb_por_1k_tokens"] = round(pendiente, 1)
    for f in filas:
        if f["context_length"] is None:
            st = WARN
            notas.append("/api/ps no informa `context_length`: memory_profile la guarda como contexto «desconocido» (no puede calcular la pendiente por contexto)")
            break
        if f["pedido"] and f["context_length"] != f["pedido"]:
            st = WARN
            notas.append(f"se pidió num_ctx {f['pedido']} y /api/ps dice {f['context_length']}")
    # ¿coincide el perfil de memoria con lo que acaba de verse?
    try:
        from app.providers import memory_profile
        ultimo = filas[-1]
        medido = memory_profile.measured_gib(name, digest=ultimo["digest"], ctx=ultimo["context_length"])
        real = ultimo["bytes"] / (1024 ** 3)
        if medido is None:
            notas.append("memory_profile aún no tiene la huella de este contexto (se aprende en la siguiente lectura de /api/ps)")
        elif abs(medido - real) / real > TOL_PROFILE:
            st = WARN
            notas.append(f"memory_profile dice {medido} GiB y se midió {real:.2f} GiB")
    except Exception as exc:                                       # noqa: BLE001
        notas.append(f"no se pudo consultar memory_profile: {type(exc).__name__}")
    resumen = " · ".join(f"ctx {f['pedido'] or 'por defecto'}→{f['context_length']}: {_gb(f['bytes'])} GB" for f in filas)
    return {"status": st, "modelo": name, "filas": filas, "pendiente_mb_por_1k_tokens": run.extra["huella_por_contexto"].get("pendiente_mb_por_1k_tokens"),
            "detail": resumen + (" · " + "; ".join(notas) if notas else "")}


async def _psutil_vs_vmstat(x: Ctx) -> dict:
    if platform.system() != "Darwin":
        raise Skip("solo macOS")
    d = x.run.extra.get("memoria_ventana")
    if not d or "psutil_sout" not in d:
        raise Skip("no hubo ventana de medida (el paso de contexto no se ejecutó)")
    ps_sout, ps_sin = d["psutil_sout"], d.get("psutil_sin", 0)
    comp = {k: d[k] for k in ("Pageins", "Pageouts", "Swapins", "Swapouts") if k in d}
    movimiento = max([abs(ps_sout), abs(ps_sin), *(abs(v) for v in comp.values())])
    if movimiento < MIN_BYTES_ACTIVIDAD:
        return {"status": OK, "ventana": d, "detail": f"sin actividad suficiente en {d['seg']} s (repite con un modelo grande para concluir)"}

    def cerca(a: int, b: int) -> bool:
        return max(a, b) > 0 and abs(a - b) / max(a, b) <= TOL_CONTADOR
    sout_coincide = [k for k in ("Pageouts", "Swapouts") if k in comp and cerca(ps_sout, comp[k])]
    sin_coincide = [k for k in ("Pageins", "Swapins") if k in comp and cerca(ps_sin, comp[k])]
    x.run.extra["psutil_sout_equivale_a"] = sout_coincide
    if not sout_coincide:
        return {"status": WARN, "ventana": d, "detail": f"psutil.sout ({ps_sout/1e6:.0f} MB) no coincide con Pageouts ni Swapouts de vm_stat: "
                                                       f"el vigilante de page-outs no se puede dar por válido · {comp}"}
    aviso = ""
    if "Swapouts" not in sout_coincide:
        aviso = " — OJO: mide Pageouts (también ficheros), no Swapouts (memoria anónima); el umbral de «sostenido» debe calibrarse con eso"
    return {"status": OK if "Swapouts" in sout_coincide else WARN, "ventana": d, "psutil_sout_equivale_a": sout_coincide, "psutil_sin_equivale_a": sin_coincide,
            "detail": f"psutil.sout ≈ {'/'.join(sout_coincide)} de vm_stat ({ps_sout/1e6:.0f} MB){aviso}"}


def _gpu_ollama_log() -> float | None:
    """GiB que Ollama registró como memoria disponible para Metal en su última arrancada."""
    p = Path.home() / ".ollama" / "logs" / "server.log"
    if not p.is_file():
        return None
    texto = p.read_text(encoding="utf-8", errors="replace")[-400_000:]
    vals = re.findall(r'library=Metal.*?total="([\d.]+) (GiB|MiB)"', texto)
    if not vals:
        return None
    n, u = vals[-1]
    return float(n) if u == "GiB" else float(n) / 1024


async def _limite_gpu(x: Ctx) -> dict:
    if not _es_mac_arm():
        raise Skip("solo Mac con Apple Silicon")
    from app.providers import unified_memory as um
    import psutil
    total_gb = psutil.virtual_memory().total / (1024 ** 3)
    app_gb = um.gpu_budget_gb(total_gb)
    fuente = "gpu_budget_gb"
    try:                                                               # M2: cuando exista el lector de Metal, se prefiere
        from app.hardware import gpu_limit                              # type: ignore[attr-defined]
        leido = gpu_limit.read_gib()
        if leido:
            app_gb, fuente = float(leido), "gpu_limit.read_gib"
    except Exception:                                                  # noqa: BLE001
        pass
    ollama_gb = _gpu_ollama_log()
    if ollama_gb is None:
        raise Skip("no hay línea de Metal en ~/.ollama/logs/server.log (¿Ollama arrancó desde otra cuenta?)")
    dif = abs(app_gb - ollama_gb) / ollama_gb
    st = OK if dif <= TOL_LIMITE else WARN
    return {"status": st, "app_gib": round(app_gb, 2), "ollama_gib": round(ollama_gb, 2), "fuente_app": fuente,
            "detail": f"app {app_gb:.1f} GiB ({fuente}) · Ollama {ollama_gb:.1f} GiB · diferencia {dif*100:.1f} %" + ("" if st == OK else " — la app no usa el límite real")}


async def _presion(x: Ctx) -> dict:
    if not _es_mac_arm():
        raise Skip("solo Mac con Apple Silicon")
    from app.providers import unified_memory as um
    r = await asyncio.to_thread(subprocess.run, ["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"],
                                capture_output=True, text=True, timeout=3)
    crudo = int((r.stdout or "0").strip() or 0)
    esperado = {1: "normal", 2: "aviso", 4: "critica"}.get(crudo)
    app = um.pressure_level(use_cache=False)
    st = OK if esperado == app else WARN
    return {"status": st, "sysctl": crudo, "app": app, "detail": f"sysctl={crudo} ({esperado}) · app={app}"}


async def _sin_falsa_alarma(x: Ctx) -> dict:
    if not _es_mac_arm():
        raise Skip("solo Mac con Apple Silicon")
    from app.hardware import sysmon
    s = await asyncio.to_thread(sysmon.SAMPLER.sample)                  # misma función que usa /api/sysmon
    codigos = [a["code"] for a in sysmon.alerts(s)]
    pres = s.get("memory_pressure")
    sw = s["swap"]["used_pct"]
    falsa = pres in (None, "normal") and any(c in ("swap_high", "memory_pressure_warn", "memory_pressure_critical") for c in codigos)
    return {"status": WARN if falsa else OK, "presion": pres, "swap_pct": sw, "avisos": codigos,
            "detail": f"presión={pres} · swap={sw}% · avisos={codigos or 'ninguno'}" + (" — FALSA ALARMA" if falsa else "")}


async def _banco_mismo_contexto(x: Ctx) -> dict:
    """Guarda de regresión: el banco de modelos de la Prueba debe pedir el num_ctx que usa el chat."""
    from app.diagnostics import selftest_scenarios
    try:
        fuente = inspect.getsource(selftest_scenarios._generate)
    except (OSError, TypeError):                                   # app empaquetada (PyInstaller): no hay .py que leer
        raise Skip("la app empaquetada no incluye el código fuente: este paso solo se evalúa ejecutando desde el código") from None
    if "num_ctx" in fuente:
        return {"status": OK, "detail": "el banco de modelos fija num_ctx"}
    return {"status": WARN,
            "detail": "selftest_scenarios._generate no pide num_ctx: carga el modelo con el contexto por defecto de Ollama, "
                      "y las huellas de «memoria (VRAM)» no son las del chat real (16384)"}


async def memoria_unificada(x: Ctx) -> None:
    run = x.run
    run.total_est += 6
    if not x.ollama_ok or not x.llms:
        await run.step(GROUP, "Sin LLM instalado", _sin_llm)
        return
    await run.step(GROUP, "Contexto efectivo y huella en /api/ps", lambda: _contexto_efectivo(x), timeout=900)
    await run.step(GROUP, "psutil frente a vm_stat (page-outs)", lambda: _psutil_vs_vmstat(x), timeout=20)
    await run.step(GROUP, "Límite de GPU: app frente a Ollama", lambda: _limite_gpu(x), timeout=20)
    await run.step(GROUP, "Presión de memoria: app frente a sysctl", lambda: _presion(x), timeout=20)
    await run.step(GROUP, "Sin falsa alarma de swap con presión normal", lambda: _sin_falsa_alarma(x), timeout=20)
    await run.step(GROUP, "El banco de modelos usa el num_ctx del chat", lambda: _banco_mismo_contexto(x), timeout=10)
    try:                                                                # deja cargado solo el modelo activo
        from app.providers import single_model as sm
        if x.active:
            await sm.ensure(x.base, x.active, force=True)
    except Exception:                                                   # noqa: BLE001
        pass


async def _sin_llm() -> None:
    raise Skip("Ollama apagado o sin modelos")
