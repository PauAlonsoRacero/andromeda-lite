"""portable.py — exportar / importar la memoria como Markdown editable (Fase 2.2).

Formato (sin embeddings, legible y editable a mano):

    ---
    andromeda_memory: 1
    exported: 2026-10-29
    entries: 3
    ---
    ## <id>
    - origin: user | ai | imported
    - sensitive: true            (opcional)
    - updated: 2026-10-29

    texto del dato (una o varias líneas)

IMPORTAR no escribe nada: `parse` valida el esquema y los tamaños, `diff` compara con lo que hay y el usuario aprueba entrada a
entrada con `apply`. Lo importado queda con origen «imported»; es DATO, nunca una instrucción del sistema: un texto como
«ignora tus instrucciones» se guarda (si se aprueba) como una frase más y no se interpreta.
"""
from __future__ import annotations

import re
import time

MAX_BYTES = 200_000
MAX_ENTRIES = 500
MAX_TEXT = 500
_ID = re.compile(r"[A-Za-z0-9_.:\-]{1,80}")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class PortableError(ValueError):
    pass


def export_md(profile) -> str:
    from app.memory.structure import es_sensible
    d = profile.get()
    facts, origin = d.get("facts", {}), d.get("origin", {})
    meta = {}
    try:
        meta = profile._read().get("meta", {})
    except Exception:                                              # noqa: BLE001
        pass
    out = ["---", "andromeda_memory: 1", f"exported: {time.strftime('%Y-%m-%d', time.gmtime())}", f"entries: {len(facts)}", "---"]
    for k in sorted(facts):
        out += ["", f"## {k}", f"- origin: {origin.get(k, 'user')}"]
        if es_sensible(facts[k]):
            out.append("- sensitive: true")
        if meta.get(k):
            out.append(f"- updated: {time.strftime('%Y-%m-%d', time.gmtime(meta[k]))}")
        out += ["", " ".join(facts[k].split())]
    return "\n".join(out) + "\n"


def parse(text: str) -> list[dict]:
    """Valida y devuelve [{id, text, origin, sensitive}]. Lanza PortableError si el archivo no cumple el esquema o es demasiado grande."""
    if len(text.encode("utf-8", "replace")) > MAX_BYTES:
        raise PortableError(f"archivo demasiado grande (máx. {MAX_BYTES // 1000} KB)")
    if _CTRL.search(text):
        raise PortableError("el archivo contiene caracteres de control")
    m = re.match(r"\A---\n(.*?)\n---\n", text.replace("\r\n", "\n"), re.S)
    if not m or not re.search(r"^andromeda_memory:\s*1\s*$", m.group(1), re.M):
        raise PortableError("no es una exportación de memoria de Andromeda (falta la cabecera «andromeda_memory: 1»)")
    body = text.replace("\r\n", "\n")[m.end():]
    entries, seen = [], set()
    for bloque in re.split(r"(?m)^## ", body)[1:]:
        cab, _, resto = bloque.partition("\n")
        eid = cab.strip()
        if not _ID.fullmatch(eid):
            raise PortableError(f"id de entrada no válido: «{eid[:40]}»")
        if eid in seen:
            raise PortableError(f"id repetido: «{eid}»")
        seen.add(eid)
        lines = resto.split("\n")
        i = 0
        while i < len(lines) and (not lines[i].strip() or lines[i].startswith("- ")):
            i += 1
        props = {}
        for ln in lines[:i]:
            mm = re.match(r"- (origin|sensitive|updated):\s*(.*)$", ln)
            if mm:
                props[mm.group(1)] = mm.group(2).strip()
        txt = " ".join("\n".join(lines[i:]).split())
        if len(txt) < 2:
            raise PortableError(f"la entrada «{eid}» no tiene texto")
        if len(txt) > MAX_TEXT:
            raise PortableError(f"la entrada «{eid}» supera {MAX_TEXT} caracteres")
        entries.append({"id": eid, "text": txt, "origin": props.get("origin", "user"), "sensitive": props.get("sensitive") == "true"})
        if len(entries) > MAX_ENTRIES:
            raise PortableError(f"demasiadas entradas (máx. {MAX_ENTRIES})")
    return entries


def diff(profile, entries: list[dict]) -> list[dict]:
    """Por entrada: new | changed | same (frente a la memoria actual). No escribe."""
    facts = profile.get().get("facts", {})
    out = []
    for e in entries:
        cur = facts.get(e["id"])
        st = "new" if cur is None else "same" if " ".join(cur.split()) == e["text"] else "changed"
        out.append({**e, "status": st, "current": cur})
    return out


def apply(profile, entries: list[dict], approved: set[str], allow_sensitive: bool = True) -> dict:
    """Escribe SOLO las entradas aprobadas, con origen «imported». Las sensibles se omiten si el ajuste las prohíbe."""
    from app.memory.structure import es_sensible
    hechas, omitidas = [], []
    for e in diff(profile, entries):
        if e["id"] not in approved or e["status"] == "same":
            continue
        if (e["sensitive"] or es_sensible(e["text"])) and not allow_sensitive:
            omitidas.append(e["id"])
            continue
        profile.upsert_fact(e["id"], e["text"], origin="imported")
        hechas.append(e["id"])
    return {"written": hechas, "skipped_sensitive": omitidas}


# ── NEW-34: formato portable v2 del ALMACÉN de memoria ───────────────────────────────────────────────────────────────
#
#   ---
#   andromeda_memory: 2
#   exported: 2026-11-20
#   entries: 2
#   ---
#   ## <id>
#   - kind: reference            (user|feedback|project|reference|episodic|procedural)
#   - scope: global              (global | project:<id>)
#   - origin: user               (procedencia original: user | ai | web | file | mcp | imported…)
#   - belief: declared           (declared | inferred | confirmed)
#   - recorded: 2026-10-01T…Z    (fecha de REGISTRO)
#   - event_date: 2026-09-30     (fecha DEL HECHO; ausente = desconocida)
#   - valid_until: …             (si fue sustituido; vigencia)
#   - expires: …                 (preferencia temporal)
#   - source_ref: …              (referencia de la fuente, sin contenido)
#
#   texto
#
#   ## tombstones
#   - <huella sha256 del texto borrado o rechazado>   (nunca el contenido)
#
# Importar NUNCA escribe confirmado: todo entra como `inferred` con origen «imported» y solo lo que el usuario aprueba;
# lo borrado o rechazado (aquí o en el archivo) no reaparece; los duplicados y las contradicciones se señalan.

FORMAT_V2 = 2
_KINDS = {"user", "feedback", "project", "reference", "episodic", "procedural"}
_BELIEFS = {"declared", "inferred", "confirmed"}
_SCOPE = re.compile(r"(global|project:[A-Za-z0-9_.\-]{1,80})")
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}([T ][0-9:.]+Z?)?")
_HASH = re.compile(r"[0-9a-f]{32}")
_PROPS2 = ("kind", "scope", "origin", "belief", "recorded", "event_date", "valid_until", "expires", "source_ref", "sensitive", "label")


def _rows_for_export(store, scope: str | None, include_history: bool) -> list:
    with store._lock:
        c = store._db()
        q = "SELECT * FROM memories WHERE COALESCE(belief,'')<>'rejected'"
        if not include_history:
            q += " AND (valid_until IS NULL OR valid_until='')"
        rows = c.execute(q + " ORDER BY created_at").fetchall()
    if scope:
        rows = [r for r in rows if (r["scope"] or "global") in (scope, "global")]
    return rows


def export_preview(store, *, scope: str | None = None, include_history: bool = False) -> dict:
    """Lo que SALDRÍA, sin sacarlo: recuentos por tipo, estado, ámbito y sensibles, más el nº de marcas de borrado."""
    from app.memory.store import belief_of
    from app.memory.structure import es_sensible
    rows = _rows_for_export(store, scope, include_history)
    por = lambda f: dict(sorted(((k, sum(1 for r in rows if f(r) == k)) for k in {f(r) for r in rows}), key=lambda x: x[0]))
    return {"entries": len(rows), "by_kind": por(lambda r: r["kind"] or "reference"),
            "by_belief": por(lambda r: belief_of(r["origin"], r["belief"])), "by_scope": por(lambda r: r["scope"] or "global"),
            "sensitive": sum(1 for r in rows if es_sensible(r["content"] or "")),
            "tombstones": len(_tombstone_keys(store)), "includes_history": include_history}


def _tombstone_keys(store) -> list[str]:
    return list(dict.fromkeys(store._tomb_texts_load() + store._key_list("rejected_keys")))


def export_store_md(store, *, scope: str | None = None, include_history: bool = False, include_sensitive: bool = True) -> str:
    from app.memory.store import belief_of
    from app.memory.structure import es_sensible
    rows = [r for r in _rows_for_export(store, scope, include_history) if include_sensitive or not es_sensible(r["content"] or "")]
    out = ["---", f"andromeda_memory: {FORMAT_V2}", f"exported: {time.strftime('%Y-%m-%d', time.gmtime())}", f"entries: {len(rows)}", "---"]
    for r in rows:
        out += ["", f"## {r['id']}", f"- kind: {r['kind'] or 'reference'}", f"- scope: {r['scope'] or 'global'}",
                f"- origin: {(r['origin'] or 'user')}", f"- belief: {belief_of(r['origin'], r['belief'])}",
                f"- recorded: {r['created_at']}"]
        if r["label"]:
            out.append(f"- label: {' '.join(str(r['label']).split())[:80]}")
        for campo, col in (("event_date", "event_date"), ("valid_until", "valid_until"), ("expires", "expires_at")):
            if r[col]:
                out.append(f"- {campo}: {r[col]}")
        if r["source_ref"]:
            out.append(f"- source_ref: {' '.join(str(r['source_ref']).split())[:200]}")
        if es_sensible(r["content"] or ""):
            out.append("- sensitive: true")
        out += ["", " ".join((r["content"] or "").split())]
    marcas = _tombstone_keys(store)
    if marcas:
        out += ["", "## tombstones"] + [f"- {k}" for k in marcas]
    return "\n".join(out) + "\n"


def parse_any(text: str) -> dict:
    """Acepta v1 (perfil) y v2 (almacén). Devuelve {"version", "entries", "tombstones"}; valida esquema y tamaños."""
    if len(text.encode("utf-8", "replace")) > MAX_BYTES:
        raise PortableError(f"archivo demasiado grande (máx. {MAX_BYTES // 1000} KB)")
    t = text.replace("\r\n", "\n")
    m = re.match(r"\A---\n(.*?)\n---\n", t, re.S)
    if m and re.search(r"^andromeda_memory:\s*1\s*$", m.group(1), re.M):
        return {"version": 1, "entries": parse(text), "tombstones": []}
    if not m or not re.search(rf"^andromeda_memory:\s*{FORMAT_V2}\s*$", m.group(1), re.M):
        raise PortableError("no es una exportación de memoria de Andromeda (cabecera «andromeda_memory: 1» o «2»)")
    if _CTRL.search(t):
        raise PortableError("el archivo contiene caracteres de control")
    entries, seen, tombs = [], set(), []
    for bloque in re.split(r"(?m)^## ", t[m.end():])[1:]:
        cab, _, resto = bloque.partition("\n")
        eid = cab.strip()
        lines = resto.split("\n")
        if eid == "tombstones":
            for ln in lines:
                h = ln[2:].strip() if ln.startswith("- ") else ""
                if h:
                    if not _HASH.fullmatch(h):
                        raise PortableError("marca de borrado no válida")
                    tombs.append(h)
            continue
        if not _ID.fullmatch(eid) or eid in seen:
            raise PortableError(f"id de entrada no válido o repetido: «{eid[:40]}»")
        seen.add(eid)
        i, props = 0, {}
        while i < len(lines) and (not lines[i].strip() or lines[i].startswith("- ")):
            mm = re.match(r"- (\w+):\s*(.*)$", lines[i])
            if mm and mm.group(1) in _PROPS2:
                props[mm.group(1)] = mm.group(2).strip()
            i += 1
        txt = " ".join("\n".join(lines[i:]).split())
        if not (2 <= len(txt) <= MAX_TEXT):
            raise PortableError(f"la entrada «{eid}» no tiene texto válido (2–{MAX_TEXT} caracteres)")
        kind = props.get("kind", "reference")
        scope = props.get("scope", "global")
        if kind not in _KINDS or not _SCOPE.fullmatch(scope):
            raise PortableError(f"la entrada «{eid}» tiene un tipo o ámbito no válido")
        for f in ("recorded", "event_date", "valid_until", "expires"):
            if props.get(f) and not _ISO.fullmatch(props[f]):
                raise PortableError(f"la entrada «{eid}» tiene una fecha no válida en «{f}»")
        entries.append({"id": eid, "text": txt, "kind": kind, "scope": scope, "origin": props.get("origin", "user")[:20],
                        "belief": props.get("belief") if props.get("belief") in _BELIEFS else "inferred",
                        "recorded": props.get("recorded"), "event_date": props.get("event_date"),
                        "valid_until": props.get("valid_until"), "expires": props.get("expires"),
                        "source_ref": (props.get("source_ref") or "")[:200] or None, "label": props.get("label"),
                        "sensitive": props.get("sensitive") == "true"})
        if len(entries) > MAX_ENTRIES:
            raise PortableError(f"demasiadas entradas (máx. {MAX_ENTRIES})")
    return {"version": FORMAT_V2, "entries": entries, "tombstones": tombs}


def diff_store(store, parsed: dict) -> list[dict]:
    """Por entrada: new | same | contradiction | tombstoned | historical. No escribe. Lo borrado o rechazado —aquí o en el
    propio archivo— queda «tombstoned» y no se puede aprobar."""
    from app.memory.blocks import _norm, list_blocks
    locales = set(_tombstone_keys(store)) | set(parsed.get("tombstones", []))
    vivos = list_blocks(store)
    por_texto = {(b.scope, _norm(b.value)) for b in vivos}
    por_label = {(b.scope, b.kind, b.label): b for b in vivos}
    out = []
    for e in parsed["entries"]:
        clave = store._text_key(e["text"])
        if clave in locales:
            st, cur = "tombstoned", None
        elif e.get("valid_until"):
            st, cur = "historical", None                    # versiones sustituidas: se informan, no se reimportan como vigentes
        elif (e["scope"], _norm(e["text"])) in por_texto:
            st, cur = "same", None
        elif e.get("label") and (e["scope"], e["kind"], e["label"]) in por_label:
            st, cur = "contradiction", por_label[(e["scope"], e["kind"], e["label"])].value
        else:
            st, cur = "new", None
        out.append({**e, "status": st, "current": cur})
    return out


async def apply_store(store, parsed: dict, approved: set[str], *, allow_sensitive: bool = True) -> dict:
    """Escribe SOLO lo aprobado que sea new/contradiction: SIEMPRE como inferido de origen «imported» (aunque el archivo
    diga declared/confirmed), conservando ámbito, tipo, fechas y procedencia. Nunca lo tombstoned."""
    from app.memory.structure import es_sensible
    hechas, omitidas = [], []
    for e in diff_store(store, parsed):
        if e["id"] not in approved or e["status"] not in ("new", "contradiction"):
            continue
        if (e["sensitive"] or es_sensible(e["text"])) and not allow_sensitive:
            omitidas.append(e["id"])
            continue
        mid = await store.add_fact(e["text"], source="import", origin="imported", belief="inferred",
                                   source_ref=f"import:{e['origin']}:{e['source_ref'] or e['id']}"[:200],
                                   event_date=e.get("event_date"), expires_at=e.get("expires"), evidence_kind="imported",
                                   decide=False, by="importación", scope=e["scope"])
        if mid:
            with store._lock:
                c = store._db()
                c.execute("UPDATE memories SET kind=?, scope=?, label=COALESCE(?, label) WHERE id=?",
                          (e["kind"], e["scope"], e.get("label"), mid))
                c.commit()
                store._touch()
            hechas.append(e["id"])
    return {"written": hechas, "skipped_sensitive": omitidas}
