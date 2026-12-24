"""memory/blocks.py — la memoria como BLOQUES tipados con procedencia (P15 + §11.8), sobre la tabla `memories` existente.

No hay una segunda base: la migración 3 añade a cada hecho `kind` (user|feedback|project|reference|episodic|procedural),
`label`, `char_limit`, `scope` (global o project:<id>) y `critical` (decisiones y datos críticos, separados del resumen de
conversación). Ya existían `origin`, `confidence`, `created_at`, `accessed_at` (último uso), `valid_until` y
`superseded_by` (supersedes al revés: el viejo apunta al nuevo).

  · index_md(): INDEX.md generado (una línea por bloque `[tipo] label: resumen ≤80`), tope 400 tokens estimados; solo
    bloques confirmados (origen externo sin confirmar NO entra) y del ámbito pedido. En incógnito no se inyecta.
  · update_block(): toda edición queda en `memory_log` con diff; el MODELO solo puede editar bloques de origen inferido
    (`ai`/`inferred`) con confianza ≤ 0,6; tocar uno del usuario exige confirmación (devuelve `needs_confirmation`).
  · consolidate(): fusiona duplicados, resuelve contradicciones (gana el más reciente; el anterior queda como histórico,
    nunca se borra a ciegas) y caduca episodios de poca utilidad. Con `model` usa el extractor v2 (P14) con esquema.
"""
from __future__ import annotations

import difflib
import json
import re
import sqlite3
import time
from dataclasses import dataclass

KINDS = ("user", "feedback", "project", "reference", "episodic", "procedural")
EXTERNOS = {"web", "mcp", "file", "externo", "rag"}
INFERIDOS = {"ai", "inferred", "inferido"}
INDEX_MAX_TOKENS = 400
MODEL_MAX_CONFIDENCE = 0.6
EPISODIC_TTL_DAYS = 90


def migration_3(conn: sqlite3.Connection) -> None:
    """Bloques: tipo, etiqueta, límite, ámbito y crítico. Los recuerdos actuales: referencia (usuario) o inferido."""
    for col, tipo in (("kind", "TEXT"), ("label", "TEXT"), ("char_limit", "INTEGER DEFAULT 200"),
                      ("scope", "TEXT DEFAULT 'global'"), ("critical", "INTEGER DEFAULT 0")):
        conn.execute(f"ALTER TABLE memories ADD COLUMN {col} {tipo}")       # nombres fijos, sin entrada externa
    conn.execute("UPDATE memories SET kind = CASE WHEN category IN ('preference','style') THEN 'feedback' "
                 "WHEN source LIKE 'project%' THEN 'project' ELSE 'reference' END")
    conn.execute("UPDATE memories SET origin='ai' WHERE origin IS NULL AND source IN ('chat-llm','agent')")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_scope ON memories(scope)")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _tok(s: str) -> int:
    return int(len(s) / 3.2) + 1


def _label(text: str) -> str:
    pal = re.findall(r"[\wáéíóúñüç]+", text.lower())[:4]
    return "-".join(pal) or "dato"


@dataclass
class Block:
    id: str
    label: str
    kind: str
    value: str
    char_limit: int
    origin: str
    confidence: float | None
    created: str
    updated: str | None
    last_used: str | None
    supersedes: str | None
    scope: str
    critical: bool
    confirmed: bool
    belief: str = "declared"
    event_date: str | None = None
    expires_at: str | None = None

    def as_dict(self) -> dict:
        return {**self.__dict__, "descripcion": self.value[:80]}


def _row(r, prev: dict[str, str]) -> Block:
    """NEW-24: `confirmed` = lo DECLARÓ el usuario o lo CONFIRMÓ. Antes valía «origen no externo», y un dato deducido por
    la IA (`ai`) contaba como confirmado: era una hipótesis presentada como hecho."""
    from app.memory.store import belief_of
    origin = (r["origin"] or "user").lower()
    keys = r.keys()
    belief = belief_of(origin, r["belief"] if "belief" in keys else None)
    return Block(r["id"], r["label"] or _label(r["content"]), r["kind"] or "reference", r["content"], int(r["char_limit"] or 200),
                 origin, r["confidence"], r["created_at"], r["valid_from"], r["accessed_at"], prev.get(r["id"]),
                 r["scope"] or "global", bool(r["critical"]), belief in ("declared", "confirmed"), belief,
                 r["event_date"] if "event_date" in keys else None, r["expires_at"] if "expires_at" in keys else None)


def list_blocks(store, *, scope: str | None = None, include_history: bool = False) -> list[Block]:
    with store._lock:
        c = store._db()
        if include_history:
            rows = c.execute("SELECT * FROM memories ORDER BY created_at").fetchall()
        else:
            rows = c.execute("SELECT * FROM memories WHERE (valid_until IS NULL OR valid_until='') "
                             "AND COALESCE(belief,'')<>'rejected' ORDER BY created_at").fetchall()
        prev = {r["superseded_by"]: r["id"] for r in c.execute("SELECT id, superseded_by FROM memories WHERE superseded_by IS NOT NULL")}
    out = [_row(r, prev) for r in rows]
    if scope is not None:                    # §11.8: memoria de proyecto aislada; la global solo si el proyecto la admite
        out = [b for b in out if b.scope in (scope, "global")] if not scope.startswith("only:") else \
              [b for b in out if b.scope == scope[5:]]
    return out


def visibles(store, *, scope: str | None = None) -> list[Block]:
    """Bloques que pueden entrar en el contexto: lo declarado y lo confirmado; lo inferido por la IA entra MARCADO como
    inferido (hipótesis, no hecho); lo de origen externo sin confirmar, lo rechazado y lo caducado no entran."""
    ahora = _now()
    return [b for b in list_blocks(store, scope=scope)
            if (b.confirmed or (b.belief == "inferred" and b.origin not in EXTERNOS))
            and not (b.expires_at and b.expires_at <= ahora)]


def index_md(store, *, scope: str | None = None, incognito: bool = False, max_tokens: int = INDEX_MAX_TOKENS) -> tuple[str, int]:
    """INDEX.md: críticos primero, luego el resto por uso reciente; corta al tope de tokens. Devuelve (texto, tokens)."""
    if incognito:
        return "", 0
    bl = visibles(store, scope=scope)
    bl.sort(key=lambda b: (not b.critical, -(time.mktime(time.strptime((b.last_used or b.created)[:19], "%Y-%m-%dT%H:%M:%S"))
                                              if (b.last_used or b.created) else 0)))
    lineas, total = ["# Memoria (índice)"], _tok("# Memoria (índice)")
    for b in bl:
        resumen = b.value if len(b.value) <= 80 else b.value[:79].rsplit(" ", 1)[0] + "…"
        fecha = f"({b.created[:10]}) " if b.created else ""     # MEJORAS-R5: sin fecha, «¿qué dije primero?» no tiene respuesta
        linea = f"- [{b.kind}{'·crítico' if b.critical else ''}{'·inferido' if not b.confirmed else ''}] {b.label}: {fecha}{resumen}"
        if total + _tok(linea) > max_tokens:
            lineas.append(f"- … y {len(bl) - (len(lineas) - 1)} más (usa memory_search)")
            break
        lineas.append(linea)
        total += _tok(linea)
    texto = "\n".join(lineas) if len(lineas) > 1 else ""
    return texto, _tok(texto) if texto else 0


class EditDenied(Exception):
    pass


def update_block(store, block_id: str, *, value: str | None = None, label: str | None = None, kind: str | None = None,
                 critical: bool | None = None, confirm: bool = False, by: str = "user") -> dict:
    """Edita un bloque y lo registra con diff. by='model' → solo origen inferido con confianza ≤ 0,6."""
    with store._lock:
        c = store._db()
        r = c.execute("SELECT * FROM memories WHERE id=?", (block_id,)).fetchone()
        if r is None:
            raise KeyError(block_id)
        origin = (r["origin"] or "user").lower()
        from app.memory.store import belief_of
        creencia = belief_of(origin, r["belief"] if "belief" in r.keys() else None)
        if creencia == "rejected":
            raise KeyError(block_id)
        if by == "model":
            if origin not in INFERIDOS or creencia in ("declared", "confirmed") or \
                    (r["confidence"] is not None and float(r["confidence"]) > MODEL_MAX_CONFIDENCE):
                if not confirm:
                    return {"ok": False, "needs_confirmation": True,
                            "motivo": "es un dato del usuario (o de alta confianza): el usuario debe confirmarlo"}
        if kind is not None and kind not in KINDS:
            raise ValueError(f"tipo no válido: {kind}")
        nuevo = value if value is not None else r["content"]
        lim = int(r["char_limit"] or 200)
        if len(nuevo) > lim:
            raise ValueError(f"el bloque admite {lim} caracteres como mucho")
        diff = "\n".join(difflib.unified_diff([r["content"]], [nuevo], lineterm="", n=0))
        c.execute("UPDATE memories SET content=?, label=COALESCE(?, label), kind=COALESCE(?, kind), "
                  "critical=COALESCE(?, critical), valid_from=?, origin=CASE WHEN ?='user' THEN 'user' ELSE origin END, "
                  "belief=CASE WHEN ?='user' THEN 'declared' ELSE belief END WHERE id=?",
                  (nuevo, label, kind, None if critical is None else int(critical), _now(), by, by, block_id))
        if nuevo != r["content"]:
            # AUD-MEM-05: el vector era el del texto ANTERIOR: una consulta por el dato viejo seguía encontrando el bloque por
            # significado. Sin vector queda pendiente de reindexar (stale_count/backfill) y se busca por palabras mientras tanto.
            c.execute("UPDATE memories SET vec=NULL, vec_scheme=NULL WHERE id=?", (block_id,))
        store._log(c, "edit", block_id, None, {"diff": diff, "antes": r["content"][:200], "label": label, "kind": kind}, by)
        c.commit()
        store._touch()
    return {"ok": True, "diff": diff}


def confirm_block(store, block_id: str) -> bool:
    """El usuario confirma un dato (inferido o de origen externo): pasa a `confirmed`, entra al índice como hecho y el modelo
    ya no puede editarlo. El ORIGEN se conserva (antes se reescribía a 'user' y se perdía la procedencia). Confirmar un dato
    no aprueba ninguna herramienta ni operación: es memoria, no permiso."""
    with store._lock:
        c = store._db()
        n = c.execute("UPDATE memories SET belief='confirmed', confidence=1.0 WHERE id=? AND COALESCE(belief,'')<>'rejected'",
                      (block_id,)).rowcount
        if n:
            store._log(c, "confirm", block_id, None, {}, "user")
            c.commit()
            store._touch()
    return bool(n)


def reject_block(store, block_id: str) -> bool:
    """El usuario rechaza una hipótesis: sale del índice y de la búsqueda y no vuelve desde inferencias (NEW-19/24)."""
    return store.reject(block_id)


def _norm(t: str) -> str:
    return re.sub(r"\W+", " ", t.lower()).strip()


def _supersede(c, store, viejo: str, nuevo: str, motivo: str, by: str) -> None:
    c.execute("UPDATE memories SET valid_until=?, superseded_by=? WHERE id=?", (_now(), nuevo, viejo))
    store._log(c, "supersede", viejo, nuevo, {"motivo": motivo}, by)


def _insert_unified(c, store, viejo: Block, texto: str, tipo: str, motivo: str, by: str) -> str:
    """«Gana el más reciente»: el texto unificado entra como derivado inferido y el viejo queda como histórico."""
    import uuid
    nid = str(uuid.uuid4())
    fila = c.execute("SELECT root_id, category FROM memories WHERE id=?", (viejo.id,)).fetchone()
    raiz = (fila[0] if fila else None) or viejo.id
    cat = (fila[1] if fila else None) or "general"           # PMN-003: el derivado conserva el tema del original
    c.execute("INSERT INTO memories (id, content, embedding, source, category, importance, created_at, origin, "
              "confidence, kind, label, scope, critical, valid_from, root_id, evidence_kind, belief) "
              "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (nid, texto, "", "consolidacion", cat, 0.5, _now(), viejo.origin, viejo.confidence,
               tipo if tipo in KINDS else viejo.kind, viejo.label, viejo.scope, int(viejo.critical), _now(), raiz, "derived",
               "inferred"))
    c.execute("INSERT OR IGNORE INTO memory_evidence (mem_id, root, kind, source_ref, ts) VALUES (?,?,?,?,?)",
              (nid, raiz, "derived", None, _now()))
    store._log(c, "add", nid, None, {"text": texto, "motivo": motivo}, by)
    _supersede(c, store, viejo.id, nid, motivo or "contradicción", by)
    return nid


def _still_live(c, viejo_id: str, contenido: str) -> bool:
    fila = c.execute("SELECT content, valid_until, belief FROM memories WHERE id=?", (viejo_id,)).fetchone()
    return not (fila is None or fila["valid_until"] or fila["content"] != contenido or (fila["belief"] or "") == "rejected")


def apply_unified(store, ref_id: str, before: str, after: str, *, kind: str = "", reason: str = "", by: str = "user") -> str | None:
    """NEW-11: aplica UNA propuesta de unificación aprobada. None si el bloque ya no existe, cambió o se rechazó (un borrado
    concurrente no resucita ni crea derivados)."""
    with store._lock:
        c = store._db()
        if not _still_live(c, ref_id, before):
            return None
        viejo = next((b for b in list_blocks(store) if b.id == ref_id), None)
        if viejo is None:
            return None
        nid = _insert_unified(c, store, viejo, after, kind, reason, by)
        c.commit()
        store._touch()
    return nid


async def consolidate(store, *, model=None, now: float | None = None, by: str = "consolidador", propose: bool = False) -> dict:
    """Duplicados exactos (normalizados) → se queda el más reciente; contradicciones (con modelo: acciones update del
    extractor v2) → gana el más reciente y el anterior queda en el histórico; episodios sin uso > 90 días → caducan.
    Nunca borra: todo pasa por valid_until/superseded_by y es deshacible desde el registro.
    `propose=True` (NEW-11, revisión periódica): lo que sugiere el modelo NO se aplica; vuelve en `propuestas_items`."""
    now = now or time.time()
    res = {"duplicados": 0, "contradicciones": 0, "caducados": 0, "obsoletos": 0}
    with store._lock:
        bl = list_blocks(store)                   # instantánea y escritura bajo el mismo lock (RLock): sin ventana de cambio
        c = store._db()
        vistos: dict[str, Block] = {}
        for b in sorted(bl, key=lambda x: x.created or ""):
            k = (b.scope, _norm(b.value))
            if k in vistos:
                _supersede(c, store, vistos[k].id, b.id, "duplicado", by)
                res["duplicados"] += 1
            vistos[k] = b
        limite = now - EPISODIC_TTL_DAYS * 86400
        for b in bl:
            if b.kind == "episodic" and not b.critical:
                usado = b.last_used or b.created
                try:
                    t = time.mktime(time.strptime(usado[:19], "%Y-%m-%dT%H:%M:%S"))
                except (TypeError, ValueError):
                    continue
                if t < limite:
                    c.execute("UPDATE memories SET valid_until=? WHERE id=?", (_now(), b.id))
                    store._log(c, "expire", b.id, None, {"motivo": "episodio sin uso"}, by)
                    res["caducados"] += 1
        c.commit()
        store._touch()
    if model is not None:
        from app.memory import extractor_v2 as x2
        vivos = list_blocks(store)               # instantánea; la inferencia corre SIN el lock de la base
        try:
            acciones = await x2.run(model, "", "", vivos, mode="consolidar")
        except Exception as exc:                 # noqa: BLE001 — las reglas ya se aplicaron; el fallo se informa saneado
            code = getattr(exc, "status", None) or getattr(getattr(exc, "response", None), "status_code", None)
            res["modelo_error"] = type(exc).__name__ + (f" HTTP {code}" if isinstance(code, int) else "")
            return res
        por_id = {b.id: b for b in vivos}
        if propose:
            res["propuestas"], res["propuestas_items"] = 0, []
        with store._lock:
            c = store._db()
            for a in acciones:
                if a["op"] == "update" and a["ref_id"] in por_id:
                    viejo = por_id[a["ref_id"]]
                    # revisión tras el await: si el bloque cambió, se retiró o se superó mientras el modelo pensaba, no se pisa
                    if not _still_live(c, viejo.id, viejo.value):
                        res["obsoletos"] += 1
                        continue
                    sin_apoyo = unsupported_new_facts(store, viejo.value, a["texto"], viejo.scope)
                    if sin_apoyo:                  # PMN-003: la revisión enlaza/deduplica/historiza; no inventa hechos
                        res["sin_soporte"] = res.get("sin_soporte", 0) + 1
                        continue
                    if propose:
                        res["propuestas_items"].append({"ref_id": viejo.id, "before": viejo.value, "after": a["texto"],
                                                        "kind": a["tipo"], "reason": a["motivo"] or "", "scope": viejo.scope})
                        res["propuestas"] += 1
                        continue
                    _insert_unified(c, store, viejo, a["texto"], a["tipo"], a["motivo"] or "contradicción", by)
                    res["contradicciones"] += 1
            c.commit()
            store._touch()
    return res


# ── PMN-003: vista canónica de notas por tema (índice breve + detalle bajo demanda) ─────────────────────────────────────
# NO es un segundo almacén: se calcula en cada llamada desde `memories` + `memory_evidence`. La revisión solo enlaza,
# deduplica o historiza lo sustentado: un derivado sin apoyo en lo ya guardado se rechaza (ver `unsupported_new_facts`).
NOTES_DETAIL_MAX = 20                      # notas por tema en una respuesta: un tema largo no se inyecta entero
NOTE_TEXT_MAX = 400
_HISTORY_RE = re.compile(r"\b(antes|antiguamente|anterior(?:mente)?|previa(?:mente)?|previous(?:ly)?|before|used to|earlier|"
                         r"cambi[óo]|changed|history|historial|historia|avant|vorher|abans)\b", re.I)


def wants_history(query: str) -> bool:
    """¿La pregunta es por lo de ANTES (versiones anteriores, cambios)? Solo entonces se adjunta la historia."""
    return bool(_HISTORY_RE.search(query or ""))


def _topic_of(category: str | None, kind: str | None) -> str:
    cat = (category or "").strip().lower()
    return cat if cat and cat != "general" else (kind or "reference")


def _evidence(c, ids: list[str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {i: [] for i in ids}
    for i in range(0, len(ids), 500):
        lote = ids[i:i + 500]
        q = ",".join("?" * len(lote))
        for r in c.execute(f"SELECT mem_id, root, kind, source_ref, ts FROM memory_evidence WHERE mem_id IN ({q}) ORDER BY id",  # nosec B608 — solo '?'
                           lote):
            out[r["mem_id"]].append({"root": r["root"], "kind": r["kind"], "ref": r["source_ref"], "ts": r["ts"]})
    return out


def _note(r, ev: list[dict], state: str, historia: list[dict]) -> dict:
    keys = r.keys()
    origen = (r["origin"] or "user").lower()
    from app.memory.store import belief_of
    return {"id": r["id"], "topic": _topic_of(r["category"], r["kind"]), "text": (r["content"] or "")[:NOTE_TEXT_MAX],
            "source_ids": [e["root"] for e in ev] or [r["root_id"] or r["id"]], "sources": ev,
            "captured": r["created_at"], "event_date": r["event_date"] if "event_date" in keys else None,
            "vigencia": {"state": state, "valid_until": r["valid_until"] or None,
                         "expires_at": (r["expires_at"] if "expires_at" in keys else None) or None},
            "confidence": r["confidence"], "origin": origen,
            "belief": belief_of(origen, r["belief"] if "belief" in keys else None), "history": historia}


def topic_notes(store, scope: str | None = None, *, include_history: bool = False) -> dict:
    """Vista canónica por tema de lo vigente en `scope` (misma regla de visibilidad que `visibles`). Cada nota lleva ids de
    fuente, fecha de captura y del hecho, vigencia, confianza y —si se pide— la cadena de versiones que sustituyó.
    Devuelve {topics: {tema: [nota…]}, index: [{topic, count, ids}]}: el índice es breve; el detalle va por `topic_detail`."""
    vivos = {b.id for b in visibles(store, scope=scope)}
    with store._lock:
        c = store._db()
        filas = {r["id"]: r for r in c.execute("SELECT * FROM memories").fetchall()}
        ev = _evidence(c, list(filas))
    previos: dict[str, list[str]] = {}
    for r in filas.values():
        if r["superseded_by"]:
            previos.setdefault(r["superseded_by"], []).append(r["id"])

    def cadena(i: str, visto: set) -> list[dict]:
        out = []
        for pid in previos.get(i, []):
            if pid in visto or pid not in filas or (filas[pid]["belief"] or "") == "rejected":
                continue
            visto.add(pid)
            f = filas[pid]
            out.append({"id": pid, "text": (f["content"] or "")[:NOTE_TEXT_MAX], "captured": f["created_at"],
                        "valid_until": f["valid_until"], "source_ids": [e["root"] for e in ev.get(pid, [])]})
            out += cadena(pid, visto)
        return out

    temas: dict[str, list[dict]] = {}
    for i in sorted(vivos, key=lambda k: (filas[k]["created_at"] or "", k)):
        r = filas[i]
        ahora = _now()
        estado = "caducada" if (r["expires_at"] and r["expires_at"] <= ahora) else "vigente"
        n = _note(r, ev.get(i, []), estado, cadena(i, {i}) if include_history else [])
        temas.setdefault(n["topic"], []).append(n)
    indice = [{"topic": t, "count": len(v), "ids": [n["id"] for n in v][:NOTES_DETAIL_MAX]}
              for t, v in sorted(temas.items(), key=lambda kv: (-len(kv[1]), kv[0]))]
    return {"topics": temas, "index": indice}


def topic_detail(store, topic: str, scope: str | None = None, *, query: str = "", include_history: bool | None = None,
                 limit: int = NOTES_DETAIL_MAX) -> dict:
    """Detalle de UN tema bajo demanda, acotado a `limit` notas (las más recientes). La historia se adjunta si se pide o si la
    pregunta es por lo de antes."""
    hist = wants_history(query) if include_history is None else include_history
    notas = topic_notes(store, scope, include_history=hist)["topics"].get(topic, [])
    lim = max(1, min(int(limit), NOTES_DETAIL_MAX))
    return {"topic": topic, "total": len(notas), "notes": notas[-lim:], "truncated": len(notas) > lim, "history": hist}


_NUM = re.compile(r"\d+|\S+@\S+|https?://\S+")
_CAP = re.compile(r"[A-ZÁÉÍÓÚÑ][\wáéíóúñü]{2,}")


def _plain(t: str) -> str:
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFKD", t or "") if not unicodedata.combining(ch)).lower()


def unsupported_new_facts(store, before: str, after: str, scope: str | None = None) -> list[str]:
    """PMN-003: cifras, URLs, correos y nombres propios (palabra con mayúscula que no aparece en minúscula en el apoyo) de
    `after` que NO están en `before` ni en ninguna nota vigente del ámbito. Lista vacía = lo derivado está sustentado; si no,
    la revisión no puede aplicarlo (enlaza, deduplica o historiza; no infiere hechos)."""
    apoyo = _plain(before) + "\n" + "\n".join(_plain(b.value) for b in list_blocks(store, scope=scope))
    palabras = set(re.findall(r"[\wñü]+", apoyo))
    fuera = [t for t in _NUM.findall(_plain(after)) if t.strip(".,;:()") not in apoyo]
    fuera += [w for w in _CAP.findall(after or "") if _plain(w) not in palabras]
    return sorted(set(fuera))


def stats(store, scope: str | None = None) -> dict:
    texto, t = index_md(store, scope=scope)
    bl = list_blocks(store, scope=scope)
    return {"bloques": len(bl), "sin_confirmar": sum(1 for b in bl if not b.confirmed),
            "por_estado": {e: sum(1 for b in bl if b.belief == e) for e in ("declared", "inferred", "confirmed")}, "indice_tokens": t,
            "indice_tope": INDEX_MAX_TOKENS, "por_tipo": {k: sum(1 for b in bl if b.kind == k) for k in KINDS}}


def as_json(bl: list[Block]) -> str:
    return json.dumps([b.as_dict() for b in bl], ensure_ascii=False)
