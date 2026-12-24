"""selftest_escala.py — «Prueba»: ¿se adapta Andromeda al contexto y a la potencia de CADA modelo? (1.2, ronda 5).

Cada paso devuelve OK / WARN / SKIP. Solo lee /api/show de los modelos instalados; el único paso que genera texto usa el modelo
activo con un prompt mínimo. Nada escribe datos del usuario.

  1. Contexto máximo: para cada LLM instalado, `num_ctx` que elegiría la app frente al máximo que declara el modelo (/api/show).
  2. Tamaño del modelo: parámetros deducidos del NOMBRE (lo que usa la app para limitar herramientas y salidas) frente a
     `details.parameter_size` de Ollama. Con `qwen3:latest` el nombre no dice nada.
  3. El tope de contexto de la app frente a la memoria: ¿la tabla por memoria se queda corta o larga respecto al modelo?
  4. Historial del chat: ¿su tamaño depende de `num_ctx`? (hoy: nº fijo de mensajes y 600 caracteres cada uno).
  5. Razonamiento: coincidencia entre la lista por nombre de la app y la capacidad `thinking` de Ollama; y, con el modelo activo
     si razona, que una respuesta corta con `think` y poco `num_predict` no se quede sin texto.
  6. Modo «Sin red»: `check_internet()` no debe abrir conexión cuando la salida de red está bloqueada.

Integración (dos líneas en selftest_flow.py): `from app.observability.selftest_escala import escala` y, justo después de
`await seguridad(x)`, `await escala(x)`.
NO verificado en macOS ni con Ollama real: se escribió en Linux con un Ollama simulado.
"""
from __future__ import annotations

import contextlib
import inspect
import re

from app.diagnostics.selftest import OK, WARN, Skip
from app.diagnostics.selftest_steps import Ctx

GROUP = "Escalado por modelo"
MAX_MODELOS = 8
TOL_PARAMS = 0.30           # la app y Ollama «coinciden» si difieren menos de un 30 %


def _memoria_gb() -> float:
    try:
        import psutil
        return psutil.virtual_memory().total / 1e9
    except Exception:                                             # noqa: BLE001
        return 0.0


def _parse_ollama_params(texto: str | None) -> float | None:
    """'30.5B' → 30.5 · '270M' → 0.27 · None si no se entiende."""
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*([BMK])", str(texto or "").upper())
    if not m:
        return None
    v = float(m.group(1))
    return {"B": v, "M": v / 1000, "K": v / 1e6}[m.group(2)]


async def _show(x: Ctx, name: str) -> dict:
    r = await x.ollama("POST", "/api/show", json={"model": name}, timeout=15)
    return r.json() if r.status_code == 200 else {}


def _max_ctx(show: dict) -> int | None:
    info = show.get("model_info") or {}
    return next((int(v) for k, v in info.items() if str(k).endswith(".context_length") and isinstance(v, (int, float))), None)


def _modelos(x: Ctx) -> list[dict]:
    if not x.ollama_ok or not x.llms:
        raise Skip("Ollama apagado o sin modelos")
    return x.llms[:MAX_MODELOS]


# ── 1. Contexto máximo ─────────────────────────────────────────────────────────────────────────────
async def _contexto_maximo(x: Ctx) -> dict:
    from app.context.numctx import choose_num_ctx
    mem = _memoria_gb()
    filas, malos = [], []
    for m in _modelos(x):
        show = await _show(x, m["name"])
        mx = _max_ctx(show)
        elegido = choose_num_ctx(m["name"], mem).num_ctx        # tal como lo llama routes/agent.py: sin máximo del modelo
        filas.append({"modelo": m["name"], "max_modelo": mx, "elegido": elegido})
        if mx and elegido > mx:
            malos.append(f"{m['name']}: pide {elegido} y el modelo admite {mx}")
    desconocidos = [f["modelo"] for f in filas if not f["max_modelo"]]
    return {"status": WARN if malos else OK, "modelos": filas, "memoria_gb": round(mem, 1),
            "detail": ("; ".join(malos)) if malos else
                      f"ningún modelo recibe más contexto del que admite ({len(filas)} comprobados"
                      + (f"; sin dato de máximo: {', '.join(desconocidos)}" if desconocidos else "") + ")"}


# ── 2. Tamaño del modelo ───────────────────────────────────────────────────────────────────────────
async def _tamano_modelo(x: Ctx) -> dict:
    from app.mcp.tool_budget import parse_params_b
    filas, sin_dato, difieren = [], [], []
    for m in _modelos(x):
        d = (m.get("details") or {})
        real = _parse_ollama_params(d.get("parameter_size"))
        nombre = parse_params_b(m["name"])
        filas.append({"modelo": m["name"], "por_nombre": nombre, "ollama": real, "familia": d.get("family")})
        if nombre is None:
            sin_dato.append(m["name"])
        elif real and abs(nombre - real) / real > TOL_PARAMS:
            difieren.append(f"{m['name']}: nombre {nombre} B / Ollama {real:.1f} B")
    notas = []
    if sin_dato:
        notas.append("la app no puede deducir el tamaño de: " + ", ".join(sin_dato) + " (usa los límites más estrictos)")
    if difieren:
        notas.append("difieren: " + "; ".join(difieren))
    return {"status": WARN if notas else OK, "modelos": filas,
            "detail": " · ".join(notas) if notas else "el tamaño por nombre coincide con el que informa Ollama"}


# ── 3. Tope de contexto frente a memoria ──────────────────────────────────────────────────────────
async def _tope_contexto(x: Ctx) -> dict:
    from app.providers.inference_tuning import context_window
    mem = _memoria_gb()
    app = context_window(mem)
    maximos = []
    for m in _modelos(x):
        mx = _max_ctx(await _show(x, m["name"]))
        if mx:
            maximos.append(mx)
    if not maximos:
        raise Skip("ningún modelo informa de su contexto máximo")
    mejor = max(maximos)
    ratio = app / mejor
    st = WARN if (mem >= 24 and ratio < 0.25) else OK
    return {"status": st, "num_ctx_app": app, "max_mayor_modelo": mejor, "memoria_gb": round(mem, 1), "ratio": round(ratio, 3),
            "detail": f"la app usa {app} tokens con {mem:.0f} GB; el modelo con más contexto admite {mejor} ({ratio:.0%}). "
                      + ("La tabla por memoria no mira el modelo ni el coste real de la caché KV." if st == WARN else "")}


# ── 4. Historial del chat ──────────────────────────────────────────────────────────────────────────
async def _historial(x: Ctx) -> dict:
    from app.harness import prompt_builder
    from app.models.schemas import ChatRequest
    campo = ChatRequest.model_fields["context_window"]
    try:
        fuente = inspect.getsource(prompt_builder.add_history)
    except (OSError, TypeError):                                   # app empaquetada (PyInstaller): no hay .py que leer
        raise Skip("la app empaquetada no incluye el código fuente: este paso solo se evalúa ejecutando desde el código") from None
    fijo_mensajes = "[:600]" in fuente
    por_mensajes = isinstance(campo.default, int)
    notas = []
    if por_mensajes:
        notas.append(f"`context_window` es un número de mensajes (por defecto {campo.default}) y no depende de num_ctx")
    if fijo_mensajes:
        notas.append("cada turno se recorta a 600 caracteres")
    if "context_window * 220" in fuente:
        notas.append("el presupuesto de compactación mezcla nº de mensajes con tokens")
    return {"status": WARN if notas else OK, "por_defecto": campo.default,
            "detail": " · ".join(notas) if notas else "el historial se dimensiona por tokens"}


# ── 5. Razonamiento ────────────────────────────────────────────────────────────────────────────────
async def _razonamiento(x: Ctx) -> dict:
    from app.providers import reasoning
    desajustes = []
    activo_razona = False
    for m in _modelos(x):
        caps = {str(c).lower() for c in ((await _show(x, m["name"])).get("capabilities") or [])}
        real, app = "thinking" in caps, reasoning.supports_thinking(m["name"])
        if m["name"] == x.active:
            activo_razona = real
        if real != app:
            desajustes.append(f"{m['name']}: Ollama {'razona' if real else 'no razona'} / la app {'sí' if app else 'no'}")
    texto_vacio = None
    if x.active and activo_razona:
        r = await x.ollama("POST", "/api/chat", timeout=240, json={
            "model": x.active, "stream": False, "think": True,
            "messages": [{"role": "user", "content": "Responde solo con la palabra: listo"}],
            "options": {"num_predict": 256}})
        if r.status_code == 200:
            msg = (r.json().get("message") or {})
            texto_vacio = not (msg.get("content") or "").strip()
    notas = []
    if desajustes:
        notas.append("la lista por nombre no coincide con las capacidades: " + "; ".join(desajustes))
    if texto_vacio:
        notas.append("con think y num_predict=256 el modelo activo no devolvió texto (el razonamiento se come el presupuesto)")
    return {"status": WARN if notas else OK, "respuesta_vacia": texto_vacio,
            "detail": " · ".join(notas) if notas else "razonamiento coherente con las capacidades de Ollama"}


# ── 6. Modo «Sin red» ──────────────────────────────────────────────────────────────────────────────
async def _sin_red(x: Ctx) -> dict:
    import httpx
    from app.core import web_search
    from app.security.netpolicy import policy
    llamadas: list[str] = []
    original = httpx.AsyncClient.get

    async def espia(self, url, *a, **k):                           # noqa: ANN001
        llamadas.append(str(url))
        raise httpx.ConnectError("bloqueado por la Prueba")

    policy.set_offline(True)
    httpx.AsyncClient.get = espia                                  # type: ignore[method-assign]
    try:
        await web_search.check_internet(timeout=1.0)
    finally:
        httpx.AsyncClient.get = original                           # type: ignore[method-assign]
        policy.set_offline(None)
    if llamadas:
        return {"status": WARN, "llamadas": llamadas,
                "detail": f"con «Sin red» activo, check_internet() intentó conectar con {llamadas[0]}"}
    return {"status": OK, "detail": "con «Sin red» no se intenta ninguna conexión"}


async def escala(x: Ctx) -> None:
    run = x.run
    run.total_est += 6
    await run.step(GROUP, "num_ctx elegido frente al máximo del modelo", lambda: _contexto_maximo(x), timeout=90)
    await run.step(GROUP, "Tamaño del modelo: nombre frente a Ollama", lambda: _tamano_modelo(x), timeout=20)
    await run.step(GROUP, "Tope de contexto de la app frente al modelo", lambda: _tope_contexto(x), timeout=90)
    await run.step(GROUP, "El historial del chat escala con num_ctx", lambda: _historial(x), timeout=10)
    await run.step(GROUP, "Razonamiento coherente con las capacidades", lambda: _razonamiento(x), timeout=300)
    await run.step(GROUP, "«Sin red» no abre conexiones", lambda: _sin_red(x), timeout=10)
    with contextlib.suppress(Exception):                               # deja cargado solo el modelo activo
        from app.providers import single_model as sm
        if x.active and x.ollama_ok:
            await sm.ensure(x.base, x.active, force=True)
