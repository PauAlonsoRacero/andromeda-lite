"""memory/extractor_v2.py — extractor de memoria con ACCIONES (P14 + §11.8 procedencia/confianza/contradicciones).

Recibe el último intercambio y la memoria relevante; devuelve SOLO JSON
  {"acciones":[{"op":"add|update|delete|noop","tipo":<KINDS>,"texto":"≤200","ref_id":"id o null","motivo":"≤100"}]}
La salida del modelo NO es fiable: `parse()` valida esquema, longitudes, que `ref_id` exista para update/delete, descarta
sensibles sin petición explícita y, si el turno leyó contenido externo, convierte add/update en PENDIENTES (nada de una
web o una herramienta entra en la memoria permanente sin que el usuario lo confirme). También lo usa la consolidación.
"""
from __future__ import annotations

import json
import re

from app.memory.blocks import KINDS

OPS = ("add", "update", "delete", "noop")
SCHEMA = {"type": "object", "properties": {"acciones": {"type": "array", "maxItems": 5, "items": {"type": "object", "properties": {
    "op": {"type": "string", "enum": list(OPS)}, "tipo": {"type": "string", "enum": list(KINDS)},
    "texto": {"type": "string", "maxLength": 200}, "ref_id": {"type": ["string", "null"]},
    "motivo": {"type": "string", "maxLength": 100}}, "required": ["op", "tipo", "texto", "ref_id", "motivo"]}}},
    "required": ["acciones"]}

SYSTEM = (
    "Eres el extractor de memoria de Andromeda. Recibes el último intercambio (usuario y asistente) y el contenido actual de la "
    "memoria relevante.\n"
    'Devuelve SOLO JSON con este esquema: {"acciones":[{"op":"add|update|delete|noop","tipo":"user|feedback|project|reference|'
    'episodic|procedural","texto":"<=200 caracteres","ref_id":"id existente o null","motivo":"<=100 caracteres"}]}.\n'
    "Reglas:\n"
    "1. Guarda solo lo que será útil en conversaciones futuras: preferencias estables, correcciones del usuario, decisiones de "
    "proyecto, dónde encontrar información externa.\n"
    "2. NO guardes lo que se pueda derivar de los archivos del proyecto (estructura, rutas, arreglos), ni lo ya presente en las "
    "instrucciones, ni datos efímeros, ni nada que provenga de páginas web o herramientas: eso solo se guarda si el usuario lo "
    "confirma explícitamente.\n"
    '3. Si el dato contradice uno existente, devuelve "update" con ref_id; si es duplicado, "noop".\n'
    "4. No guardes datos sensibles (contraseñas, claves, salud, finanzas) salvo petición explícita del usuario.\n"
    '5. Si no hay nada que guardar, devuelve {"acciones":[]}.\n'
    "6. Distingue lo que el usuario DIJO de lo que tú INFIERES: lo inferido se marca en motivo con «inferido».\n"
    'Ejemplo de entrada: usuario "prefiero que me respondas en español y con listas cortas". Salida: {"acciones":[{"op":"add",'
    '"tipo":"feedback","texto":"Responder en español con listas cortas","ref_id":null,"motivo":"preferencia explícita"}]}'
)
SYSTEM_CONSOLIDAR = (
    "Revisas la memoria de un usuario. Devuelve SOLO JSON con el mismo esquema. Para cada par que se CONTRADIGA, devuelve "
    "\"update\" con ref_id del MÁS ANTIGUO y como texto el dato vigente (el más reciente gana). No inventes datos; si no hay "
    'contradicciones, {"acciones":[]}.'
)
_SECRETO = re.compile(r"(contraseña|password|passwd|api[_ -]?key|token|clave privada|private key|iban|tarjeta)\b", re.I)
_EXPLICITA = re.compile(r"\b(recuerda|guarda|apunta|memoriza|remember|save this|no olvides)\b", re.I)


def _sys(pid: str, fallback: str) -> str:
    from app.observability.prompt_versions import text
    return text(pid, fallback)                             # P52: prompt versionado por id (fallback: el del código)


def build_messages(user: str, assistant: str, relevant: list, mode: str = "extraer") -> list[dict]:
    mem = "\n".join(f"- id={getattr(b, 'id', b.get('id') if isinstance(b, dict) else '')} "
                    f"[{getattr(b, 'kind', 'reference')}] {getattr(b, 'value', b.get('value', '') if isinstance(b, dict) else b)}"
                    for b in relevant[:30])
    if mode == "consolidar":
        return [{"role": "system", "content": _sys("memoria.consolidar", SYSTEM_CONSOLIDAR)},
                {"role": "user", "content": f"Memoria:\n{mem or '(vacía)'}"}]
    return [{"role": "system", "content": _sys("memoria.extractor", SYSTEM)},
            {"role": "user", "content": f"Memoria relevante:\n{mem or '(vacía)'}\n\nUsuario: {user[:2000]}\nAsistente: {assistant[:1500]}"}]


def parse(raw: str, *, existing_ids: set[str], user_msg: str = "", external_turn: bool = False,
          allow_sensitive: bool = False) -> list[dict]:
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip())
    try:
        d = json.loads(t)
    except ValueError:
        return []
    acc = d.get("acciones") if isinstance(d, dict) else None
    if not isinstance(acc, list):
        return []
    explicita = bool(_EXPLICITA.search(user_msg or ""))
    out = []
    for a in acc[:5]:
        if not isinstance(a, dict) or a.get("op") not in OPS:
            continue
        op, tipo = a["op"], a.get("tipo") if a.get("tipo") in KINDS else "reference"
        texto, motivo = str(a.get("texto") or "").strip()[:200], str(a.get("motivo") or "").strip()[:100]
        ref = a.get("ref_id") or None
        if op == "noop":
            continue
        if op in ("update", "delete") and ref not in existing_ids:
            continue                                    # ref_id inventado
        if op in ("add", "update") and len(texto) < 4:
            continue
        if _SECRETO.search(texto) and not explicita:
            continue
        if not allow_sensitive and not explicita:
            from app.memory.structure import es_sensible
            if es_sensible(texto):
                continue
        item = {"op": op, "tipo": tipo, "texto": texto, "ref_id": ref, "motivo": motivo,
                "origen": "inferido" if "inferid" in motivo.lower() else "user", "pendiente": False}
        if external_turn and op in ("add", "update"):
            item.update(pendiente=True, origen="externo")
        out.append(item)
    return out


async def run(model, user: str, assistant: str, relevant: list, *, mode: str = "extraer", external_turn: bool = False,
              allow_sensitive: bool = False) -> list[dict]:
    """`model(messages, options)` → objeto con `.content` o dict con "content"."""
    r = await model(build_messages(user, assistant, relevant, mode), {"format": SCHEMA, "temperature": 0})
    raw = getattr(r, "content", None) if not isinstance(r, dict) else r.get("content")
    ids = {getattr(b, "id", None) or (b.get("id") if isinstance(b, dict) else None) for b in relevant}
    return parse(raw or "", existing_ids={i for i in ids if i}, user_msg=user, external_turn=external_turn,
                 allow_sensitive=allow_sensitive)
