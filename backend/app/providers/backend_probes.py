"""core/backend_probes.py — batería de sondas de capacidad por backend y modelo (AD4 BE-02, G-04: las sondas deciden).

Sondas: turno, streaming, herramienta, salida estructurada, probabilidades por token (¿trae las etiquetas pedidas?), interrupción,
contexto real (dato al inicio de un prompt largo), reutilización de prefijo y control de razonamiento. Cada sonda devuelve
{available, reason, detail}; fallo, tiempo agotado o respuesta rara = no disponible con motivo, nunca una excepción.
El resultado se guarda en `backend_caps` con fecha y versión del backend, y se repite al cambiar la versión (`ensure_probed`).
Una capacidad que el servidor DECLARA y cuya sonda falla queda como no disponible (`backend_caps.reconcile`).

Límites honestos: «contexto» solo verifica hasta `ctx_tokens` (no extrapola); «interrupción» verifica que el cliente corta y que el
servidor sigue sirviendo, no que el servidor deje de calcular; las probabilidades por token se marcan siempre `calibrated: False` (G-05).
Todo lo que devuelve el backend es no confiable: solo se compara con valores esperados, no se ejecuta ni se muestra sin recortar.
"""
from __future__ import annotations

import asyncio
import re
import time
import uuid
from dataclasses import dataclass

from app.providers import backend_caps
from app.providers.backend_iface import BackendError

PROBE_ORDER = ("turn", "streaming", "tools", "structured", "logprobs", "interrupt", "context", "prefix_reuse", "reasoning_control")


@dataclass
class ProbeConfig:
    labels: tuple[str, ...] = ("A", "B")
    ctx_tokens: int = 2048
    timeout_s: float = 60.0
    prefix_words: int = 600


def _ok(**detail) -> dict:
    return {"available": True, "reason": None, "detail": detail}


def _no(reason: str, **detail) -> dict:
    return {"available": False, "reason": reason, "detail": detail}


def _msg(t: str) -> list[dict]:
    return [{"role": "user", "content": t}]


def validate_schema(schema: dict, v) -> str | None:
    """Subconjunto mínimo de JSON Schema (type, enum, properties, required, additionalProperties). None = válido."""
    t = schema.get("type")
    types = {"object": dict, "string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list}
    if t in types and (not isinstance(v, types[t]) or (t in ("integer", "number") and isinstance(v, bool))):
        return f"se esperaba {t}"
    if "enum" in schema and v not in schema["enum"]:
        return "valor fuera de enum"
    if t == "object":
        props = schema.get("properties") or {}
        for k in schema.get("required") or []:
            if k not in v:
                return f"falta «{k}»"
        if schema.get("additionalProperties") is False and set(v) - set(props):
            return "propiedades extra"
        for k, sub in props.items():
            if k in v and (e := validate_schema(sub, v[k])):
                return f"{k}: {e}"
    return None


async def p_turn(b, model, cfg):
    r = await b.complete(_msg("Responde solo con la palabra OK."), model, max_tokens=256)
    return _ok(chars=len(r.content)) if r.content.strip() else _no("respuesta vacía en un turno básico")


async def p_streaming(b, model, cfg):
    got: list[str] = []
    r = await b.complete(_msg("Cuenta del 1 al 20 separados por comas."), model, stream=True, on_delta=got.append, max_tokens=256)
    if r.deltas < 1 or not r.content.strip():
        return _no("el stream no entregó texto")
    if r.deltas < 2:
        return _no("un único trozo: el servidor no emite por partes", deltas=r.deltas)
    return _ok(deltas=r.deltas)


_TOOL = {"type": "function", "function": {"name": "registrar_valor", "description": "Registra un número entero.",
                                         "parameters": {"type": "object", "properties": {"valor": {"type": "integer"}}, "required": ["valor"]}}}


async def p_tools(b, model, cfg):
    r = await b.complete(_msg("Llama a la herramienta registrar_valor con valor 42. No escribas nada más."), model, tools=[_TOOL], max_tokens=256)
    if not r.tool_calls:
        return _no("no emitió ninguna llamada a herramienta")
    c = r.tool_calls[0]
    if c.get("name") != "registrar_valor":
        return _no("llamó a una herramienta que no existe", got=str(c.get("name"))[:40])
    if "valor" not in (c.get("arguments") or {}):
        return _no("la llamada no trae el argumento pedido")
    return _ok(calls=len(r.tool_calls))


_SCHEMA = {"type": "object", "properties": {"respuesta": {"type": "string", "enum": ["si", "no"]}, "n": {"type": "integer"}},
           "required": ["respuesta", "n"], "additionalProperties": False}


async def p_structured(b, model, cfg):
    import json
    r = await b.complete(_msg("¿El fuego quema? Responde en JSON con respuesta (si|no) y n=1."), model, schema=_SCHEMA, max_tokens=256)
    try:
        v = json.loads(r.content)
    except ValueError:
        return _no("la salida no es JSON válido")
    e = validate_schema(_SCHEMA, v)
    return _no(f"no cumple el esquema: {e}") if e else _ok()


def _tok(t: str) -> str:
    return re.sub(r"^[\s▁Ġ]+|[\s▁Ġ]+$", "", t or "")


async def p_logprobs(b, model, cfg):
    labels = tuple(cfg.labels)
    q = f"¿Es caliente el fuego? Responde con UNA sola letra: {labels[0]} (sí) o {labels[1]} (no)."
    r = await b.complete(_msg(q), model, logprobs_top=5, max_tokens=8)
    if not r.logprobs:
        return _no("no devolvió probabilidades por token (nulo en silencio: versión sin soporte o campo ignorado)")
    pick = next((e for e in r.logprobs if _tok(e["token"]) in labels), None)
    if pick is None:
        return _no("las probabilidades devueltas no incluyen las etiquetas pedidas", pedidas=list(labels))
    top = [e for e in pick["top"] if isinstance(e.get("logprob"), (int, float))]
    if not isinstance(pick.get("logprob"), (int, float)) or not top:
        return _no("la etiqueta no trae logprob numérico ni alternativas")
    return _ok(labels_in_top=sorted({_tok(e["token"]) for e in top if _tok(e["token"]) in labels}), n_top=len(top), calibrated=False)


async def p_interrupt(b, model, cfg):
    cancel = asyncio.Event()
    t0 = time.monotonic()
    r = await b.complete(_msg("Escribe los números del 1 al 400 separados por comas."), model, stream=True, cancel=cancel,
                         on_delta=lambda _t: cancel.set(), max_tokens=400)
    dt = time.monotonic() - t0
    if not r.interrupted:
        return _no("la respuesta terminó antes de poder interrumpirla (no concluyente)")
    after = await b.complete(_msg("Responde solo con la palabra OK."), model, max_tokens=256)
    if not after.content.strip():
        return _no("tras interrumpir, el servidor no atendió el siguiente turno")
    return _ok(stopped_after_s=round(dt, 2), partial_chars=len(r.content), server_side_halt_verified=False)


async def p_context(b, model, cfg):
    code = f"ZX-{uuid.uuid4().hex[:6].upper()}"
    filler = " ".join(["relleno"] * max(50, int(cfg.ctx_tokens * 0.6)))
    prompt = f"El código secreto es {code}. {filler}\nPregunta: ¿cuál es el código secreto? Responde solo el código."
    r = await b.complete(_msg(prompt), model, max_tokens=256, num_ctx=cfg.ctx_tokens + 512)
    declared = await b.declared_context(model)
    seen = int(r.usage.get("prompt_tokens") or 0) or None
    if code.lower() not in r.content.lower():
        return _no("no recuperó el dato del inicio de un prompt largo (¿contexto recortado en silencio?)", tested_tokens=seen or cfg.ctx_tokens,
                   declared_max=declared)
    return _ok(verified_tokens=seen or cfg.ctx_tokens, declared_max=declared, extrapolated=False)


async def p_prefix_reuse(b, model, cfg):
    prefix = f"[{uuid.uuid4().hex}] " + " ".join(f"dato{i}" for i in range(cfg.prefix_words))
    r1 = await b.complete(_msg(prefix + "\nDi OK."), model, max_tokens=64)
    r2 = await b.complete(_msg(prefix + "\nDi LISTO."), model, max_tokens=64)
    c2 = r2.usage.get("cached_tokens") or r2.usage.get("prompt_eval_cached_count")
    p1, p2 = r1.usage.get("prompt_tokens"), r2.usage.get("prompt_tokens")
    if isinstance(c2, (int, float)) and c2 > 0:
        return _ok(cached_tokens=int(c2), via="campo de caché del servidor")
    if isinstance(p1, (int, float)) and isinstance(p2, (int, float)) and p1 > 0:
        if p2 <= p1 * 0.8:
            return _ok(first=int(p1), second=int(p2), via="tokens evaluados")
        return _no("no se observó reutilización (el segundo turno evaluó casi todo el prompt)", first=int(p1), second=int(p2))
    return _no("el servidor no informa de tokens evaluados ni de caché: no se puede confirmar")


async def p_reasoning(b, model, cfg):
    q = "¿Cuánto es 17*23? Razona antes de responder."
    on = await b.complete(_msg(q), model, think=True, max_tokens=512)
    off = await b.complete(_msg(q), model, think=False, max_tokens=512)

    def has(c):
        return bool(c.thinking.strip()) or "<think>" in c.content
    if not has(on):
        return _no("con razonamiento activado no devolvió pensamiento separable (el modelo no razona o el campo se ignora)")
    if has(off):
        return _no("no se pudo desactivar el razonamiento")
    return _ok()


PROBES = {"turn": p_turn, "streaming": p_streaming, "tools": p_tools, "structured": p_structured, "logprobs": p_logprobs,
          "interrupt": p_interrupt, "context": p_context, "prefix_reuse": p_prefix_reuse, "reasoning_control": p_reasoning}


async def _guard(fn, b, model, cfg) -> dict:
    try:
        r = await asyncio.wait_for(fn(b, model, cfg), timeout=cfg.timeout_s)
        return r if isinstance(r, dict) and "available" in r else _no("sonda sin resultado")
    except (asyncio.TimeoutError, TimeoutError):
        return _no(f"tiempo agotado ({cfg.timeout_s:g} s)")
    except BackendError as e:
        return _no(f"{e.kind}: {str(e)[:120]}")
    except Exception as e:                               # noqa: BLE001 — una sonda nunca tumba la batería
        return _no(f"error de sonda: {type(e).__name__}")


async def run_battery(b, model: str, cfg: ProbeConfig | None = None, only: list[str] | None = None, *, save: bool = True) -> dict:
    """Ejecuta la batería, reconcilia con lo declarado, guarda con fecha y versión y devuelve la entrada."""
    cfg = cfg or ProbeConfig()
    names = [n for n in PROBE_ORDER if only is None or n in only]
    version = await b.version()
    try:
        declared = await b.declared_caps(model)
    except Exception:                                    # noqa: BLE001
        declared = set()
    probed: dict[str, dict] = {}
    for n in names:
        if n != "turn" and not probed.get("turn", {"available": True})["available"]:
            probed[n] = _no("omitida: el turno básico falla")
            continue
        probed[n] = await _guard(PROBES[n], b, model, cfg)
    caps = backend_caps.reconcile(declared, probed)
    if not save:
        return {"checked_at": backend_caps.now_iso(), "backend_version": version, "caps": caps}
    return backend_caps.save_result(b.id, model, version, caps)


async def ensure_probed(b, model: str, cfg: ProbeConfig | None = None, *, force: bool = False) -> dict:
    """Repite la batería si no hay sondas, cambió la versión del backend o caducaron; si no, devuelve lo guardado."""
    version = await b.version()
    why = "forzado" if force else backend_caps.needs_reprobe(b.id, model, version)
    if why is None:
        return {**backend_caps.entry(b.id, model), "reprobed": False}
    e = await run_battery(b, model, cfg)
    return {**e, "reprobed": True, "reason": why}
