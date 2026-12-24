"""core/decide.py — DC-02: primitiva `decide(estado, pregunta, opciones, riesgo)` (Adenda 4, D1).

Convierte una decisión cerrada del modelo en UNA generación de UN token con `top_logprobs` sobre etiquetas cortas (A, B, C… o
01, 02… con relleno de ceros si hay más de 26), siempre con una opción final «ninguna / no sé». Las probabilidades se renormalizan
SOLO sobre las etiquetas permitidas.

Contrato estable (lo consume D2):  {"opcion": str, "probabilidades": {opción: p}, "calibrada": bool, ...extras}
  · `calibrada` es True solo si TODO esto se cumple: el backend/modelo declara logprobs (B1: `backend_caps.logprobs_supported`),
    llegaron los logprobs de TODAS las etiquetas y hay una temperatura guardada cuyo hash (modelo, cuantización, prompt, etiquetas)
    coincide con el actual (DC-03). En cualquier otro caso la probabilidad se marca «sin calibrar» (calibrada=False) y no se
    presenta como confianza.
  · La temperatura NUNCA cambia la opción elegida: se elige por argmax de los logprobs crudos; T>0 solo reescala las probabilidades.
  · Sin logprobs utilizables → fallback de salida estructurada (`structured`), sin probabilidades.
  · Determinista: temperatura 0 y la misma semilla; desempates por orden de etiqueta.
Regla dura: una decisión del modelo NUNCA concede permisos ni sustituye un control determinista. `decide()` se niega a operar
sobre decisiones de permisos (riesgo «permisos» o decision_id de categoría permisos) y el resultado declara `concede_permisos=False`.
EXPERIMENTAL: nada la usa todavía; los consumidores deben comprobar `enabled()` (ANDROMEDA_AD4_DECIDE=1, apagado por defecto).
Solo stdlib. Sin red: el modelo entra por `generate` (inyectable); un test usa un proveedor falso con logprobs sintéticos.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import string
from typing import Any, Awaitable, Callable

NINGUNA = "ninguna / no sé"
MAX_PLANAS = 20                 # DC-05: por encima, jerarquía (decide_jerarquico)
MAX_ABSOLUTO = 99               # etiquetas «01»…«99»
TOP_LOGPROBS = 20
RIESGOS = ("bajo", "medio", "alto", "critico")
_LETRAS = string.ascii_uppercase


class DecisionProhibida(ValueError):
    """Se intentó usar decide() donde la regla dura lo impide (permisos)."""


class OpcionesInvalidas(ValueError):
    pass


def enabled() -> bool:
    return os.environ.get("ANDROMEDA_AD4_DECIDE", "").strip().lower() in ("1", "true", "yes", "on")


# ── capacidades del backend (B1) ─────────────────────────────────────────────────────────────────────
def _caps_por_defecto(backend_id: str, model: str) -> bool:
    for mod in ("app.core.backend_caps", "backend.app.core.backend_caps"):
        try:
            m = __import__(mod, fromlist=["logprobs_supported"])
            return bool(m.logprobs_supported(backend_id, model))
        except Exception:                       # noqa: BLE001 — módulo de B1 ausente o roto = sin logprobs = «sin calibrar»
            continue
    return False


# ── etiquetas ──────────────────────────────────────────────────────────────────────────────────────────
def etiquetas(n: int) -> list[str]:
    """n etiquetas de un solo token: A…Z si n ≤ 26; si no, «01»…«NN» con relleno de ceros (ancho fijo)."""
    if n < 1 or n > MAX_ABSOLUTO:
        raise OpcionesInvalidas(f"número de etiquetas fuera de rango: {n}")
    if n <= len(_LETRAS):
        return list(_LETRAS[:n])
    ancho = len(str(n))
    return [str(i + 1).zfill(ancho) for i in range(n)]


def construir_prompt(estado: str, pregunta: str, opciones: list[str], labels: list[str]) -> str:
    lineas = [f"{lab}) {op}" for lab, op in zip(labels, opciones, strict=True)]
    return ("Responde con UNA sola etiqueta de las listadas y nada más.\n\n"
            f"Contexto:\n{estado}\n\nPregunta: {pregunta}\n\nOpciones:\n" + "\n".join(lineas) + "\n\nEtiqueta:")


def prompt_hash(prompt_plantilla: str, labels: list[str]) -> str:
    return hashlib.sha256(json.dumps([prompt_plantilla, labels], ensure_ascii=False).encode()).hexdigest()[:16]


PLANTILLA = construir_prompt("{estado}", "{pregunta}", ["{opcion}"], ["{etiqueta}"])   # estable: entra en el hash de calibración


def hash_calibracion(model: str, quant: str, labels: list[str], pregunta: str | None = None) -> str:
    """Hash de (modelo, cuantización, prompt, etiquetas[, pregunta]): cualquier cambio invalida la calibración (DC-03).
    Cierre 9-dic: la temperatura depende de LA PREGUNTA de la decisión (R2: cada decisión se calibra por separado), así que `decide()` la
    incluye. Sin `pregunta` (None) se obtiene el hash antiguo, solo para detectar calibraciones previas al cambio."""
    if pregunta is None:
        return hashlib.sha256(json.dumps([model, quant, PLANTILLA, labels], ensure_ascii=False).encode()).hexdigest()[:20]
    q = " ".join(str(pregunta).split())
    return hashlib.sha256(json.dumps([model, quant, PLANTILLA, labels, q], ensure_ascii=False).encode()).hexdigest()[:20]


# ── matemática ─────────────────────────────────────────────────────────────────────────────────────
def softmax(logits: list[float], temperatura: float = 1.0) -> list[float]:
    t = temperatura if temperatura and temperatura > 0 else 1.0
    z = [x / t for x in logits]
    m = max(z)
    e = [math.exp(x - m) for x in z]
    s = sum(e)
    return [x / s for x in e]


def _normaliza_top(top: Any) -> dict[str, float]:
    """Acepta {token: logprob} o [{token, logprob}] y devuelve {token_sin_espacios: mejor logprob}."""
    out: dict[str, float] = {}
    items = top.items() if isinstance(top, dict) else ((d.get("token"), d.get("logprob")) for d in (top or []) if isinstance(d, dict))
    for tok, lp in items:
        if tok is None or lp is None:
            continue
        k = str(tok).strip()
        if not k:
            continue
        try:
            v = float(lp)
        except (TypeError, ValueError):
            continue
        if math.isnan(v):
            continue
        if k not in out or v > out[k]:
            out[k] = v
    return out


Generate = Callable[..., Awaitable[dict]]
Structured = Callable[..., Awaitable[str]]


async def decide(estado: str, pregunta: str, opciones: list[str], riesgo: str = "medio", *,
                 generate: Generate | None = None, structured: Structured | None = None,
                 backend_id: str = "ollama", model: str = "", quant: str = "", seed: int = 0,
                 temperatura: float | None = None, hash_temperatura: str | None = None,
                 caps: Callable[[str, str], bool] | None = None, decision_id: str | None = None,
                 top_logprobs: int = TOP_LOGPROBS) -> dict:
    """Elige una opción. `generate(prompt, *, max_tokens=1, top_logprobs=N, seed=S, temperature=0)` devuelve
    {"top_logprobs": {token: logprob} | [{token, logprob}]}. `temperatura` + `hash_temperatura` vienen de DC-03 (CalibrationStore);
    solo se aplican si el hash coincide con el de este (modelo, cuantización, prompt, etiquetas). `structured(prompt, labels)`
    devuelve una etiqueta o el texto de una opción (fallback). Sin ninguno de los dos se devuelve «ninguna / no sé»."""
    if riesgo == "permisos":
        raise DecisionProhibida("las decisiones de permisos no dependen de una probabilidad ni del modelo")
    if riesgo not in RIESGOS:
        raise OpcionesInvalidas(f"riesgo no válido: {riesgo}")
    if decision_id:
        from app.core import decision_registry as reg
        d = reg.get(decision_id)
        if d is not None and (d.categoria == "permisos" or d.tipo == "regla"):
            raise DecisionProhibida(f"{decision_id} es una decisión determinista/de permisos: decide() no se usa aquí")
    if any(not str(o).strip() for o in opciones):
        raise OpcionesInvalidas("opción vacía")
    base = [str(o) for o in opciones if str(o) != NINGUNA]
    if len(set(base)) != len(base) or not base:
        raise OpcionesInvalidas("opciones vacías o repetidas")
    if len(base) > MAX_PLANAS:
        raise OpcionesInvalidas(f"{len(base)} opciones > {MAX_PLANAS}: usa decide_jerarquico (DC-05)")
    todas = base + [NINGUNA]
    labels = etiquetas(len(todas))
    prompt = construir_prompt(estado, pregunta, todas, labels)
    h_actual = hash_calibracion(model, quant, labels, pregunta)
    res = {"opcion": NINGUNA, "probabilidades": {}, "calibrada": False, "fuente": "ninguna", "etiquetas": dict(zip(labels, todas, strict=True)),
           "temperatura": 1.0, "motivo_sin_calibrar": "", "riesgo": riesgo, "hash": h_actual, "concede_permisos": False}

    soporta = (caps or _caps_por_defecto)(backend_id, model)
    top: dict[str, float] = {}
    if generate is not None and soporta:
        try:
            r = await generate(prompt, max_tokens=1, top_logprobs=top_logprobs, seed=seed, temperature=0)
            top = _normaliza_top((r or {}).get("top_logprobs"))
        except Exception as e:                  # noqa: BLE001 — fallo del proveedor = fallback
            res["motivo_sin_calibrar"] = f"error del proveedor: {type(e).__name__}"
    elif generate is not None:
        res["motivo_sin_calibrar"] = "el backend/modelo no declara logprobs"
    presentes = [lab for lab in labels if lab in top]
    if presentes:
        lp = [top[lab] for lab in presentes]
        # opción = argmax de los logprobs CRUDOS (desempate: primera etiqueta); la temperatura no interviene
        elegida = presentes[max(range(len(lp)), key=lambda i: (lp[i], -i))]
        faltan = [lab for lab in labels if lab not in top]
        usa_t = temperatura is not None and hash_temperatura == h_actual and not faltan and soporta
        t = float(temperatura) if usa_t else 1.0
        probs = softmax(lp, t)
        res.update(opcion=res["etiquetas"][elegida], fuente="logprobs", temperatura=t,
                   probabilidades={res["etiquetas"][lab]: round(p, 6) for lab, p in zip(presentes, probs, strict=True)},
                   calibrada=bool(usa_t))
        if faltan:
            res["motivo_sin_calibrar"] = f"faltan logprobs de {len(faltan)} etiqueta(s)"
        elif not usa_t:
            if temperatura is None:
                res["motivo_sin_calibrar"] = "sin temperatura guardada"
            elif hash_temperatura == hash_calibracion(model, quant, labels):
                res["motivo_sin_calibrar"] = "calibración antigua, hecha sin la pregunta de la decisión: recalibra esta decisión (DC-03)"
            else:
                res["motivo_sin_calibrar"] = "hash de calibración distinto (modelo, cuantización, prompt, etiquetas o pregunta)"
        return res
    if structured is not None:                  # fallback: salida estructurada, sin probabilidades
        try:
            raw = str(await structured(prompt, labels, seed=seed) or "").strip()
        except Exception as e:                  # noqa: BLE001
            raw, res["motivo_sin_calibrar"] = "", f"fallback estructurado falló: {type(e).__name__}"
        if raw in res["etiquetas"]:
            res["opcion"] = res["etiquetas"][raw]
        elif raw in todas:
            res["opcion"] = raw
        res.update(fuente="estructurada")
        res["motivo_sin_calibrar"] = res["motivo_sin_calibrar"] or "salida estructurada: sin logprobs"
        return res
    res["motivo_sin_calibrar"] = res["motivo_sin_calibrar"] or "sin logprobs ni salida estructurada"
    return res


async def decide_jerarquico(estado: str, pregunta: str, grupos: dict[str, list[str]], riesgo: str = "medio", **kw) -> dict:
    """DC-05: con más de ~20 opciones, primero el grupo y luego la opción dentro del grupo (dos decisiones planas).
    La probabilidad conjunta es el producto; `calibrada` solo si lo son las dos etapas. «ninguna» en cualquier etapa corta."""
    if not grupos or any(not v for v in grupos.values()):
        raise OpcionesInvalidas("grupos vacíos")
    g = await decide(estado, pregunta + " (elige la categoría)", list(grupos), riesgo, **kw)
    if g["opcion"] == NINGUNA or g["opcion"] not in grupos:
        return {**g, "grupo": None, "etapas": 1}
    o = await decide(estado, pregunta, grupos[g["opcion"]], riesgo, **kw)
    conj = {opt: round(g["probabilidades"].get(g["opcion"], 0.0) * p, 6) for opt, p in o["probabilidades"].items()} if o["probabilidades"] else {}
    return {**o, "grupo": g["opcion"], "probabilidades": conj, "calibrada": bool(g["calibrada"] and o["calibrada"]), "etapas": 2}
