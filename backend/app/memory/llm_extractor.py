"""
memory/llm_extractor.py — extracción de recuerdos con un modelo pequeño, EN SEGUNDO PLANO (§4.6).

  · Opt-in (`andromeda_mem_llm_extract`, apagado por defecto): consume CPU/GPU después de responder.
  · Nunca en incógnito, nunca sobre órdenes de memoria, nunca sin un modelo pequeño ya instalado
    (no descarga nada por su cuenta).
  · Salida JSON con esquema (`format` de Ollama) y `confidence`; por debajo del umbral no se guarda.
  · Todo lo guardado lleva origin="ai" y queda en `memory_log` → el usuario lo revisa y lo deshace
    (`GET /api/memory/log`, `POST /api/memory/log/{id}/undo`).
  · La regex (`extractor.py`) se queda para «recuerda que…» y patrones obvios; esto sólo añade lo que ella no ve.
  · Un modelo pequeño se equivoca: por eso hay umbral, límite de 3 hechos por turno, filtro de sensibles,
    descarte de preguntas/hipotéticos y deduplicación contra lo que ya hay (decide_op en el almacén).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re

logger = logging.getLogger("andromeda.memory.llm_extractor")

MIN_CONFIDENCE = 0.7
MAX_FACTS = 3
MIN_USER_CHARS = 25
MAX_PENDING = 2

TOPICS = ("nombre", "idioma", "ubicacion", "profesion", "empresa", "estudios", "proyecto", "objetivo", "stack",
          "hardware", "gustos", "disgustos", "favoritos", "persona", "horario", "estilo", "preferencia", "otro")

# Modelos pequeños, por orden de preferencia (nombre base o con etiqueta). Sólo se usa uno ya instalado.
# 01-dic (CATALOGO-GAMAS-01DIC): generación nueva delante; las antiguas siguen detrás por si solo hay una de ellas instalada.
SMALL_MODELS = ("qwen3.5:4b", "phi4-mini", "granite4.1:3b", "ministral-3:3b", "gemma4:e4b", "qwen3:4b", "qwen3:1.7b", "qwen2.5:3b", "llama3.2:3b", "gemma3:4b", "gemma3:1b", "phi4-mini",
                "qwen2.5:1.5b", "llama3.2:1b")

SCHEMA = {
    "type": "object",
    "properties": {"facts": {"type": "array", "maxItems": MAX_FACTS, "items": {
        "type": "object",
        "properties": {"text": {"type": "string"}, "topic": {"type": "string", "enum": list(TOPICS)},
                       "confidence": {"type": "number"}},
        "required": ["text", "topic", "confidence"]}}},
    "required": ["facts"],
}

SYSTEM = (
    "Extraes datos DURADEROS sobre el usuario a partir de SU mensaje (no del asistente). "
    "Devuelve JSON {\"facts\": [...]}. Cada hecho: frase corta en tercera persona implícita, en el idioma del usuario "
    "(p. ej. «Estudia ASIR»), un topic de la lista y confidence entre 0 y 1. "
    "Reglas: sólo lo que el usuario afirma de sí mismo y seguirá siendo cierto dentro de meses. "
    "NO guardes preguntas, órdenes, tareas del momento, hipótesis, planes dudosos, datos de terceros ni nada que el usuario "
    "no haya dicho. Si no hay nada, devuelve {\"facts\": []}. Máximo 3."
)

_EFIMERO = re.compile(r"\b(hoy|ahora mismo|esta (tarde|noche|mañana)|mañana|today|right now|tonight|tomorrow)\b", re.I)
_PREGUNTA = re.compile(r"^\s*[¿?]|\?\s*$")


def pick_small_model(installed: list[str], *, forced: str | None = None) -> str | None:
    """Un modelo pequeño YA instalado. `forced` (ajuste) manda si está instalado. Sin candidato → None."""
    nombres = {n.lower(): n for n in installed}
    if forced:
        f = forced.lower()
        return nombres.get(f) or nombres.get(f + ":latest")
    for cand in SMALL_MODELS:
        if cand in nombres:
            return nombres[cand]
    return None


def should_run(user_msg: str) -> bool:
    m = (user_msg or "").strip()
    return len(m) >= MIN_USER_CHARS and not _PREGUNTA.search(m)


def parse_reply(raw: str) -> list[dict]:
    """JSON tolerante (a veces el modelo envuelve en ```). Devuelve hechos válidos y con confianza suficiente."""
    t = (raw or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        data = json.loads(t)
    except Exception:                                     # noqa: BLE001
        i, j = t.find("{"), t.rfind("}")
        if i < 0 or j <= i:
            return []
        try:
            data = json.loads(t[i:j + 1])
        except Exception:                                 # noqa: BLE001
            return []
    items = data.get("facts") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    out, vistos = [], set()
    for it in items:
        if not isinstance(it, dict):
            continue
        text = str(it.get("text") or "").strip().rstrip(".")
        topic = str(it.get("topic") or "otro").strip().lower()
        try:
            conf = float(it.get("confidence"))
        except (TypeError, ValueError):
            continue
        if topic not in TOPICS:
            topic = "otro"
        if not (6 <= len(text) <= 200) or not 0.0 <= conf <= 1.0 or conf < MIN_CONFIDENCE:
            continue
        if _EFIMERO.search(text) or text.endswith("?"):
            continue
        k = text.lower()
        if k in vistos:
            continue
        vistos.add(k)
        out.append({"text": text, "topic": topic, "confidence": round(conf, 2)})
    return out[:MAX_FACTS]


async def extract(chat, user_msg: str) -> list[dict]:
    """`chat` es un ChatFn (messages, opts) → ModelReply. Una sola llamada, sin herramientas, con esquema."""
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user_msg[:2000]}]
    reply = await chat(msgs, {"format": SCHEMA})
    return parse_reply(getattr(reply, "content", "") or "")


_pending = 0


async def run_background(*, chat, user_msg: str, store, profile, allow_sensitive: bool, source_ref: str | None = None) -> int:
    """Extrae y guarda. Nunca lanza: devuelve cuántos hechos se guardaron. Con la cola llena, descarta el turno."""
    global _pending
    if _pending >= MAX_PENDING or not should_run(user_msg):
        return 0
    _pending += 1
    try:
        facts = await asyncio.wait_for(extract(chat, user_msg), timeout=90)
        from app.memory.extractor import topic_key
        from app.memory.structure import es_sensible
        guardados = 0
        # El clasificador de sensibles está pensado para frases en 1.ª persona (lo que escribe el usuario);
        # el modelo reformula en 3.ª («Tiene diabetes»), así que se comprueba TAMBIÉN el mensaje original.
        msg_sensible = es_sensible(user_msg)
        for f in facts:
            if not allow_sensitive and (msg_sensible or es_sensible(f["text"])):
                continue
            frase = f["text"][0].upper() + f["text"][1:]
            if store is not None:
                before = await store.add_fact(frase, source="chat-llm", category="preference", origin="ai",
                                              confidence=f["confidence"], source_ref=source_ref, by="extractor-llm")
                if not before:
                    continue
            if profile is not None:
                profile.upsert_fact(topic_key(f["topic"], frase), frase, origin="ai")
            guardados += 1
        return guardados
    except Exception as exc:                              # noqa: BLE001
        logger.debug("extracción con modelo falló: %s", exc)
        return 0
    finally:
        _pending -= 1
