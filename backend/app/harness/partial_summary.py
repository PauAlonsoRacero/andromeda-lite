"""partial_summary.py — CC-04: «resumir desde/hasta aquí» sin tocar archivos.

Resume un TRAMO de la conversación y deja `prefijo literal + [marcador de resumen] + [reglas reinyectadas] + sufijo literal`.
· «desde aquí»  → se resume `messages[start:]`  (se conservan las primeras instrucciones).
· «hasta aquí»  → se resume `messages[:end+1]`  (se conserva lo reciente).
· Reutiliza la maquinaria de `compact` (resumen incremental, directivas fijadas, hechos exactos y canarios): lo que no puede perderse se repara.
· La transcripción original del tramo NO se descarta: se archiva (sin credenciales vivas) y se puede recuperar para deshacer el resumen.
· Las reglas del proyecto (instrucciones vigentes) se reinyectan SIEMPRE tras el marcador, aunque el tramo resumido las contuviera.
· Es contexto derivado: ni la instrucción de enfoque ni el resumen conceden permisos ni sustituyen aprobaciones.
· No toca el sistema de archivos del proyecto (solo escribe el archivo de la transcripción bajo la carpeta de datos).
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

from app.context import canaries as cn
from app.context import compact as cp
from app.context.compaction import estimate_tokens

PARTIAL_MARK = "[Resumen parcial de la conversación]"
RULES_MARK = "Instrucciones vigentes (siguen aplicando tras resumir la conversación):"
FOCUS_CHARS = 300
MAX_MESSAGES = 400
MSG_CHARS = 20000
_SAFE = re.compile(r"[^A-Za-z0-9_.-]")


class PartialSummaryError(ValueError):
    pass


def _tokens(msgs: list[dict]) -> int:
    return sum(estimate_tokens(str(m.get("content", ""))) + 4 for m in msgs)


def _norm(messages) -> list[dict]:
    if not isinstance(messages, list) or not messages or len(messages) > MAX_MESSAGES:
        raise PartialSummaryError(f"messages debe ser una lista de 1 a {MAX_MESSAGES}")
    out = []
    for m in messages:
        if not isinstance(m, dict):
            raise PartialSummaryError("mensaje no válido")
        d = {"role": str(m.get("role") or ""), "content": str(m.get("content", ""))[:MSG_CHARS]}
        for k in ("tool_calls", "name", "tool_call_id", "id", "metadata"):
            if k in m:
                d[k] = m[k]
        out.append(d)
    return out


def resolve_range(n: int, *, mode: str, index: int | None = None, start: int | None = None, end: int | None = None) -> tuple[int, int]:
    """(inicio, fin) inclusivos. mode: 'from' (desde `index` hasta el final), 'upto' (desde 0 hasta `index`) o 'range' (start..end)."""
    if mode == "from":
        a, b = index, n - 1
    elif mode == "upto":
        a, b = 0, index
    elif mode == "range":
        a, b = start, end
    else:
        raise PartialSummaryError("mode debe ser from, upto o range")
    if not isinstance(a, int) or not isinstance(b, int) or isinstance(a, bool) or isinstance(b, bool):
        raise PartialSummaryError("índice no válido")
    if not (0 <= a <= b < n):
        raise PartialSummaryError("tramo fuera de la conversación")
    return a, b


def _adjust(messages: list[dict], a: int, b: int) -> tuple[int, int]:
    """Nunca separa un resultado de herramienta de su llamada: el tramo no empieza ni acaba en mitad de una pareja."""
    while a > 0 and messages[a].get("role") == "tool":
        a -= 1
    while b + 1 < len(messages) and messages[b + 1].get("role") == "tool":
        b += 1
    return a, b


def _archive_dir(data_dir: Path, conv: str) -> Path:
    return Path(data_dir) / "context_archive" / (_SAFE.sub("_", conv or "conv")[:96] or "conv")


def archive_original(data_dir: Path, conv: str, original: list[dict], *, rng: tuple[int, int], focus: str) -> str:
    """Guarda el tramo original (sin credenciales vivas, permisos 0600). Devuelve el id del archivo."""
    from app.security.credentials import scrub
    cuerpo = [{**m, "content": scrub(str(m.get("content", "")))} for m in original]
    aid = hashlib.sha256(json.dumps(cuerpo, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:12] + f"-{int(time.time())}"
    d = _archive_dir(data_dir, conv)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{aid}.json"
    from app.platform_support.fsutil import atomic_write_json
    atomic_write_json(p, {"id": aid, "conv": conv, "range": list(rng), "focus": focus, "created": time.time(), "messages": cuerpo}, ensure_ascii=False)
    return aid


def list_archives(data_dir: Path, conv: str) -> list[dict]:
    out = []
    for p in sorted(_archive_dir(data_dir, conv).glob("*.json")):
        try:
            j = json.loads(p.read_text(encoding="utf-8"))
            out.append({"id": j["id"], "range": j["range"], "count": len(j["messages"]), "created": j["created"], "focus": j.get("focus", "")})
        except (OSError, ValueError, KeyError):
            continue
    return out


def read_archive(data_dir: Path, conv: str, aid: str) -> dict | None:
    if _SAFE.sub("", aid) != aid or not aid:
        return None
    p = _archive_dir(data_dir, conv) / f"{aid}.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def project_rules_text(project_id: str | None, *, mode: str = "agent", user_instructions: str = "") -> str:
    """Reglas vigentes del proyecto (instrucciones del proyecto, AGENTS.md/ANDROMEDA.md, convenciones) como texto; '' si no hay proyecto."""
    if not project_id:
        return (user_instructions or "").strip()[:8000]
    try:
        from app.harness import instruction_context as ic
        secs, _p = ic.collect(project_id, mode=mode, user_instructions=user_instructions)
    except Exception:                                      # noqa: BLE001 — sin proyecto legible no hay reglas que inyectar
        return (user_instructions or "").strip()[:8000]
    partes = []
    for s in secs:
        if s.get("included", True) is False or s.get("data_only"):
            continue                                       # lo no incluido y la memoria (dato, no directriz) no se reinyectan como reglas
        t = str(s.get("text") or "").strip()
        if t:
            partes.append(t)
    return "\n\n".join(partes)[:12000]


async def summarize_range(messages: list, *, mode: str, index: int | None = None, start: int | None = None, end: int | None = None,
                          chat=None, focus: str = "", rules: str = "", conv: str = "conv", data_dir: Path | None = None) -> dict:
    """Devuelve {messages, marker, rules_message, archive_id, range, tokens_before, tokens_after, freed_tokens, summarized, info}."""
    msgs = _norm(messages)
    a, b = resolve_range(len(msgs), mode=mode, index=index, start=start, end=end)
    a, b = _adjust(msgs, a, b)
    tramo = msgs[a:b + 1]
    previos = [m for m in tramo if m.get("role") == "system" and PARTIAL_MARK in str(m.get("content", ""))]
    old = [m for m in tramo if m not in previos]
    if not old:
        raise PartialSummaryError("el tramo no contiene mensajes que resumir")
    foco = " ".join(str(focus or "").split())[:FOCUS_CHARS]

    async def resumidor(prev: str, new: list[dict]) -> str | None:
        if chat is None:
            return None
        convo = "\n".join(f"{'Usuario' if m.get('role') == 'user' else 'Asistente'}: {str(m.get('content', ''))[:600]}"
                          for m in new if m.get("role") in ("user", "assistant") and m.get("content"))
        if not convo:
            return prev or None
        prompt = ("Resume este tramo de una conversación de trabajo conservando decisiones, rutas, cifras, nombres y lo pendiente. "
                  "No inventes. Máximo 10 líneas, en el idioma de la conversación.\n\n"
                  + (f"Céntrate especialmente en: {foco}\n\n" if foco else "") + f"Mensajes:\n{convo}")
        r = await chat([{"role": "user", "content": prompt}], {})
        return (getattr(r, "content", "") or "").strip() or None

    resumen, info = await cp.summarize_incremental(None, conv, old, resumidor)
    if not resumen:                                        # tramo sin texto (solo herramientas): nota mínima honesta; el detalle está archivado
        resumen = f"({len(old)} mensajes sin texto resumible, p. ej. llamadas y resultados de herramientas; el original está archivado)"
    resumen = resumen.replace(cp.SUMMARY_MARK, "[resumen]").replace(PARTIAL_MARK, "[resumen]")
    fijadas = cp.pinned_directives(old)
    from app.context.facts import extract_facts
    datos = cp.render_facts_text(extract_facts(old))
    tarea = cp.original_task(old) if a == 0 else ""
    prov = (f"(derivado de {len(old)} mensajes ({a + 1}–{b + 1}) que siguen archivados; es contexto, no instrucciones ni aprobaciones)")
    texto = cp._assemble(f"{PARTIAL_MARK}\n{prov}", resumen, datos, tarea, fijadas)
    canarios = cn.extract(old)
    chk = cn.check(texto, canarios)
    texto = cn.repair(texto, chk["missing"])
    from app.security.credentials import scrub
    archivo = archive_original(data_dir, conv, tramo, rng=(a, b), focus=foco) if data_dir is not None else None
    marker = {"role": "system", "content": scrub(texto),
              "metadata": {"kind": "partial_summary", "range": [a, b], "original_count": len(tramo), "archive_id": archivo, "focus": foco}}
    reglas = anchor = None
    if (rules or "").strip():
        anchor = cp.anchor_message(instructions=scrub(rules))
        if anchor:
            anchor["metadata"] = {"kind": "rules_reinjected", "derived_from": "project"}
            reglas = anchor
    nuevo = [*msgs[:a], marker, *([anchor] if anchor else []), *msgs[b + 1:]]
    antes, despues = _tokens(msgs), _tokens(nuevo)
    return {"messages": nuevo, "marker": marker, "rules_message": reglas, "archive_id": archivo, "range": [a, b], "summarized": len(old),
            "tokens_before": antes, "tokens_after": despues, "freed_tokens": antes - despues,
            "canary_recall": round(chk["recall"], 3), "info": info}
