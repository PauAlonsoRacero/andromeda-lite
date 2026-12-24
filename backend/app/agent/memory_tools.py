"""agent/memory_tools.py — herramientas de memoria para el agente (§4.6, §4.17-4).

  · memory_read(path)   — lee el índice (path vacío) o un archivo de memoria. Sólo lectura.
  · memory_search(query)— busca hechos por significado + palabras. Sólo lectura.
  · memory_write(path, line) — añade UN dato a un archivo. ACTIVA por defecto fuera de incógnito (como la memoria de Claude: se
    guarda sin preguntar cada vez); se rechaza en incógnito, respeta el filtro de temas sensibles y marca el dato como «escrito por
    la IA» para que el usuario lo revise y lo deshaga en el panel de memoria. Tras leer contenido externo pasa por «pendiente».
  · memory_edit(old, new) — corrige un dato ya guardado.  · memory_forget(query) — olvida lo que mencione eso.
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path

from app.execution.tools import Tool, ToolContext, ToolError, ToolRegistry, _obj, _str
from app.memory import index as mindex


# ── AND-82: volcado a memoria ANTES de limpiar o compactar ─────────────────────────────────────────────────────────────
FLUSH_MAX_SECONDS = 5.0          # tiempo máximo del volcado completo: pasado, se deja de escribir y se limpia igualmente (no bloquea el turno)
FLUSH_MAX_NOTES = 8
FLUSH_MIN_CHARS = 12             # una nota con menos contenido útil que esto se considera vacía y no se escribe
FLUSH_NOTE_CHARS = 400
FLUSH_PATH = "notas/notas"


def _deny(ctx: ToolContext, axis: str) -> bool:
    """PMN-006: incógnito, o la política de memoria del turno (ctx.extra['memory_policy']) apaga ese eje (read|write|search)."""
    pol = ctx.extra.get("memory_policy")
    return bool(ctx.extra.get("incognito") or (isinstance(pol, dict) and pol.get(axis) is False))


def flush_available(ctx: ToolContext) -> bool:
    """¿Se puede escribir en memoria en este turno? (no incógnito, política con escritura y hay memoria de proyecto o perfil)."""
    return bool(not _deny(ctx, "write") and (ctx.extra.get("project_id") or ctx.extra.get("memory_profile") is not None))


def build_flush_note(item: dict, today: str) -> str | None:
    """Nota con PROCEDENCIA (qué herramienta, de qué resultado/artefacto, fecha) y solo los campos relevantes del resultado.
    Los secretos se ocultan antes de extraer nada (credentials.scrub + redactor de spill). None si no queda contenido útil:
    nunca notas vacías ni «copias» del resultado entero."""
    from app.mcp.spill import relevant_fields
    from app.security.redact import redact_secrets
    texto, _ = redact_secrets(str(item.get("text") or ""))
    util = " ".join(relevant_fields(texto, max_chars=300).split())
    if len(util) < FLUSH_MIN_CHARS:
        return None
    tool = " ".join(str(item.get("tool") or "herramienta").split())[:60]
    aid = item.get("artifact_id")
    ref = f"resultado: {aid}" if aid else "resultado: sin artefacto (no recuperable)"
    return f"[volcado previo a limpiar contexto · {today} · origen: {tool} · {ref}] {util}"[:FLUSH_NOTE_CHARS]


def make_flush_writer(ctx: ToolContext):
    """Escritor del volcado: pasa por `memory_write` (incógnito, filtro de sensibles, turno contaminado → PENDIENTE de aprobación, memoria
    del proyecto). Devuelve el texto de la herramienta."""
    return lambda nota: _t_write(ctx, {"path": FLUSH_PATH, "line": nota})


async def flush_observations(items: list[dict], *, write, max_seconds: float = FLUSH_MAX_SECONDS, today: str | None = None,
                             max_notes: int = FLUSH_MAX_NOTES) -> dict:
    """Vuelca a memoria un dato relevante de cada observación que se va a vaciar, con TIEMPO MÁXIMO explícito (`max_seconds`, total).
    Devuelve solo contadores (nunca texto): {"written","pending","skipped_empty","errors","timed_out","seen"}.
    Las escrituras son síncronas (corren en un hilo); si una excede el tiempo restante se abandona la espera y se sigue sin ella."""
    import datetime
    dia = today or datetime.date.today().isoformat()
    out = {"seen": len(items), "written": 0, "pending": 0, "skipped_empty": 0, "errors": 0, "timed_out": False}
    limite = time.monotonic() + max(0.0, float(max_seconds))
    vistas: set[str] = set()
    for it in items:
        if out["written"] + out["pending"] >= max_notes:
            break
        nota = build_flush_note(it, dia)
        if nota is None:
            out["skipped_empty"] += 1
            continue
        if nota in vistas:
            continue
        vistas.add(nota)
        restante = limite - time.monotonic()
        if restante <= 0:
            out["timed_out"] = True
            break
        try:
            res = await asyncio.wait_for(asyncio.to_thread(write, nota), timeout=restante)
        except asyncio.TimeoutError:
            out["timed_out"] = True
            break
        except Exception:                                   # noqa: BLE001 — volcar es una ayuda: el fallo no impide limpiar
            out["errors"] += 1
            continue
        out["pending" if str(res).startswith("NO se ha guardado") else "written"] += 1
    return out


def _profile(ctx: ToolContext):
    p = ctx.extra.get("memory_profile")
    if p is None or _deny(ctx, "read"):
        raise ToolError("la memoria no está disponible en esta conversación")
    return p


def _arg(a: dict, *names: str) -> str:
    """Primer argumento presente entre varios nombres: los modelos pequeños dicen `text`, `content` o `fact` en vez de `line`."""
    for n in names:
        v = a.get(n)
        if v is not None and str(v).strip():
            return " ".join(str(v).split())
    return ""


def _path_ok(path: str) -> str:
    """Ruta de memoria válida o la de notas: escribir un dato no debe fallar por no acertar el nombre del archivo."""
    return path if mindex.parse_path(path) is not None else "notas/notas"


def _t_read(ctx: ToolContext, a: dict) -> str:
    prof = _profile(ctx)
    path = _arg(a, "path", "file", "name", "archivo")
    try:
        return mindex.read_file(prof, path)
    except ValueError:
        # Ruta inventada: en vez de un error, el índice real para que el modelo elija (o vea que no hay nada guardado).
        return f"No existe «{path}» en la memoria. Esto es lo que hay:\n{mindex.read_file(prof, '')}"


def _t_search(ctx: ToolContext, a: dict) -> str:
    q = _arg(a, "query", "text", "q", "search", "what")
    if not q:
        raise ToolError("indica qué buscar (query)")
    if _deny(ctx, "read"):
        raise ToolError("la memoria no está disponible en esta conversación")
    try:
        k = min(max(int(a.get("k") or 5), 1), 10)
    except (TypeError, ValueError):
        k = 5
    store = ctx.extra.get("memory_store")
    pid = ctx.extra.get("project_id")
    from app.memory import scope_policy                    # PMN-005: el proyecto ve lo suyo y (salvo que se apague) lo global; nunca lo de otro
    scope = (scope_policy.scope_for_project(pid) or f"project:{pid}") if pid else None
    from app.memory.recall import RecallResult, query_ref
    if store is None:
        rr = RecallResult("unavailable", [], "store_missing", scope or "global", query_ref(q), False, False)
    else:
        try:
            coro = store.search_status(q, k=k, scope=scope) if hasattr(store, "search_status") else store.search(q, k=k)
            try:
                asyncio.get_running_loop()
            except RuntimeError:                   # hilo de trabajo sin bucle (lo normal en el agente)
                rr = asyncio.run(coro)
            else:
                rr = _run_in_thread(coro)
            if not isinstance(rr, RecallResult) and getattr(rr, "recall", None) is not None:
                rr = rr.recall                      # RecallList de store.search: ya trae su estado
            if not isinstance(rr, RecallResult):    # almacén antiguo: lista simple, completitud desconocida
                rr = RecallResult("found" if rr else "partial", list(rr), "" if rr else "search_unavailable",
                                  scope or "global", query_ref(q), bool(rr), not rr)
        except Exception:                          # noqa: BLE001 — p. ej. el modelo de embeddings no está instalado: no es un error del usuario
            rr = RecallResult("unavailable", [], "query_failed", scope or "global", query_ref(q), False, True)
    lineas = [f"- {r['content']} ({(r.get('created_at') or '')[:10]}"
              f"{', inferido' if r.get('belief') == 'inferred' else ''}"
              f"{', origen: ' + str(r.get('source')) if str(r.get('source') or '').startswith('seed:') else ''})"   # NEW-65: cita su origen
              for r in rr.items]
    prof = ctx.extra.get("memory_profile")
    if not lineas and prof is not None:            # respaldo por palabras sobre los datos del perfil
        import re
        pal = {w for w in re.findall(r"\w{4,}", _norm(q))}
        for v in prof.get().get("facts", {}).values():
            if pal & set(re.findall(r"\w{4,}", _norm(v))):
                lineas.append(f"- {v}")
        lineas = lineas[:k]
    # NEW-22: decir el LÍMITE de la consulta; «sin coincidencias» solo si la búsqueda fue completa
    aviso = rr.explain()
    if not lineas:
        if store is None and prof is not None:     # solo hay perfil: se miró entero, pero el almacén de recuerdos no existe
            return ("(sin coincidencias en el perfil de memoria; el almacén de recuerdos no está activado, así que no "
                    "puedo afirmar que no se hablara de ello)")
        if rr.status == "no_match":
            return "(sin coincidencias en la memoria: la búsqueda fue completa en este alcance)" + _wiki_lines(ctx, q, scope)
        return f"[memoria: {rr.status}] {aviso}" + _wiki_lines(ctx, q, scope)
    return "\n".join(lineas) + (f"\n[memoria: {rr.status}] {aviso}" if aviso else "") + _wiki_lines(ctx, q, scope)


def _wiki_lines(ctx: ToolContext, q: str, scope: str | None) -> str:
    """NEW-36: páginas de la wiki aprobadas que coinciden, con sus fuentes (se pueden abrir). Son resúmenes derivados."""
    dd = ctx.extra.get("data_dir")
    if not dd or _deny(ctx, "read"):
        return ""
    try:
        from app.memory import wiki
        rr = wiki.search(dd, q, scope=scope, k=2, chat_store=getattr(ctx, "chat_store", None))
    except Exception:                                  # noqa: BLE001 — la wiki es un extra: su fallo no rompe la búsqueda
        return ""
    if not rr.items:
        return ""
    out = ["\nPáginas de la wiki (resúmenes derivados; cita la fuente, no la página):"]
    for p in rr.items:
        fuentes = "; ".join(f"[{s['n']}] {s['title']} ({s['date']}) {s['open']}" for s in p["sources"][:5])
        out.append(f"## {p['title']}{' (corregida por la persona)' if p['edited'] else ''}\n{p['body'][:1200]}\nFuentes: {fuentes}")
    return "\n".join(out)


def _run_in_thread(coro):
    """El manejador es síncrono pero se llama desde un hilo con bucle propio: se ejecuta la corrutina en otro hilo."""
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        return ex.submit(asyncio.run, coro).result(timeout=60)


def _project_guard(ctx: ToolContext) -> str | None:
    """Id del proyecto si el chat es de un proyecto (la memoria va entonces a la del proyecto); falla si el turno está contaminado."""
    if _deny(ctx, "write"):
        raise ToolError("la memoria no está disponible para escribir en esta conversación (solo lectura o desactivada): no se ha guardado nada")
    pid = ctx.extra.get("project_id")
    if pid and ctx.extra.get("tainted"):
        raise ToolError("este turno ha leído contenido externo: no se guarda nada en la memoria del proyecto sin que el usuario lo pida directamente")
    return pid or None


def _t_write(ctx: ToolContext, a: dict) -> str:
    pid = _project_guard(ctx)
    if pid:
        from app.memory import project_memory as pm
        try:
            linea = pm.add(pid, _arg(a, "line", "text", "content", "fact", "value", "memory", "note", "dato", "data"))
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        return f"Guardado en la memoria DEL PROYECTO: «{linea[:120]}». Solo se usará en las conversaciones de este proyecto; el usuario la ve y edita en el panel del proyecto."
    prof = _profile(ctx)
    texto = _arg(a, "line", "text", "content", "fact", "value", "memory", "note", "dato", "data")
    a = {**a, "path": _path_ok(_arg(a, "path", "file", "name", "archivo"))}
    from app.memory.structure import es_sensible
    if es_sensible(texto) and not ctx.extra.get("allow_sensitive", True):
        raise ToolError("ese dato trata un tema sensible y «Incluir temas sensibles» está apagado: no se ha guardado")
    if ctx.extra.get("tainted"):
        # Fase 2.2: este turno ya leyó contenido externo. Nada entra en la memoria sin que el usuario lo apruebe.
        from app.memory.pending import PendingStore
        if mindex.parse_path(str(a.get("path") or "")) is None:
            raise ToolError("ruta de memoria no válida")
        ds = ctx.extra.get("data_dir")
        if ds is None:
            raise ToolError("este turno ha leído contenido externo y no se puede guardar en la memoria sin tu aprobación")
        PendingStore(ds).add(str(a["path"]), texto, ctx.extra.get("taint_reason") or "contenido externo", str(ctx.extra.get("conv_id") or ""),
                           origin=origin_from_taint(ctx.extra.get("taint_kinds")))
        return ("NO se ha guardado: este turno ha leído contenido externo, así que el dato queda PENDIENTE de que el usuario lo apruebe "
                "en el panel de memoria. Díselo.")
    try:
        clave = mindex.write_line(prof, str(a.get("path") or ""), texto, origin="ai")
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    _store_call(ctx, lambda s: s.add_fact(texto, source="agent", category="general", origin="ai"))   # índice semántico; NEW-24: lo escribe la IA → inferido
    return (f"Guardado en la memoria ({a['path']}): «{texto[:120]}». Queda marcado como escrito por la IA y el usuario puede revisarlo o "
            "deshacerlo en el panel de memoria. Se aplicará al contexto en la próxima conversación; memory_read ya lo ve.")


def _store_call(ctx: ToolContext, make_coro):
    """Ejecuta una operación del almacén semántico desde el hilo de la herramienta; nunca rompe la herramienta (best effort)."""
    store = ctx.extra.get("memory_store")
    if store is None:
        return None
    try:
        return _run_in_thread(make_coro(store))
    except Exception:                                         # noqa: BLE001 — el perfil ya quedó bien; el índice semántico se recompone
        return None


def _norm(t: str) -> str:
    import re
    return re.sub(r"[^\w]+", " ", (t or "").lower()).strip()


def _t_edit(ctx: ToolContext, a: dict) -> str:
    """Cambia un dato ya guardado: busca el que contiene `old` y lo sustituye por `new` (el usuario puede deshacerlo en el panel)."""
    pid = _project_guard(ctx)
    if pid:
        from app.memory import project_memory as pm
        try:
            antiguo, nuevo = pm.edit(pid, _arg(a, "old", "from", "antiguo", "query", "find"), _arg(a, "new", "to", "nuevo", "text", "line", "replace"))
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        return f"Cambiado en la memoria del proyecto: «{antiguo[:100]}» → «{nuevo[:100]}»."
    prof = _profile(ctx)
    old, new = _norm(_arg(a, "old", "from", "antiguo", "query", "find")), _arg(a, "new", "to", "nuevo", "text", "line", "replace")[:500]
    if len(old) < 3 or len(new) < 4:
        raise ToolError("indica qué dato cambiar (old) y el texto nuevo (new)")
    if ctx.extra.get("tainted"):
        raise ToolError("este turno ha leído contenido externo: no se puede modificar la memoria sin que el usuario lo pida directamente")
    from app.memory.structure import es_sensible, fact_key, seccion_de
    if es_sensible(new) and not ctx.extra.get("allow_sensitive", True):
        raise ToolError("ese dato trata un tema sensible y «Incluir temas sensibles» está apagado: no se ha guardado")
    facts = prof.get().get("facts", {})
    hits = [(k, v) for k, v in facts.items() if old in _norm(v)]
    if not hits:
        raise ToolError("no hay ningún dato guardado que contenga eso; mira el índice con memory_read(path='')")
    if len(hits) > 1:
        raise ToolError("hay varios datos que coinciden: " + " | ".join(v[:80] for _, v in hits[:4]) + ". Sé más específico en old.")
    k, antiguo = hits[0]
    sec_arch = seccion_de(k)
    base = k.split(":", 1)[0] if ":" in k else "nota"
    nueva = fact_key(base, new)
    prof.replace_facts([k], {nueva: new})
    prof.upsert_fact(nueva, new, origin="ai")
    _store_call(ctx, lambda s: s.delete_texts([antiguo]))
    _store_call(ctx, lambda s: s.add_fact(new, source="agent", category="general", origin="ai"))
    return f"Cambiado en la memoria ({'/'.join(sec_arch) if sec_arch else 'memoria'}): «{antiguo[:100]}» → «{new[:100]}»."


def _t_forget(ctx: ToolContext, a: dict) -> str:
    """Olvida los datos que mencionan lo indicado (como «olvida que me gusta el azul»)."""
    pid = _project_guard(ctx)
    if pid:
        from app.memory import project_memory as pm
        try:
            quitados = pm.forget(pid, _arg(a, "query", "text", "fact", "line", "what", "old", "content"))
        except ValueError as exc:
            return f"No había nada en la memoria del proyecto sobre «{a.get('query')}» ({exc})."
        return "Olvidado en el proyecto: " + "; ".join(x[:120] for x in quitados[:8])
    prof = _profile(ctx)
    q = _arg(a, "query", "text", "fact", "line", "what", "old", "content")
    if len(q) < 3:
        raise ToolError("indica qué olvidar (query)")
    if ctx.extra.get("tainted"):
        raise ToolError("este turno ha leído contenido externo: no se puede borrar de la memoria sin que el usuario lo pida directamente")
    borradas = prof.forget_matching(q)
    # AUD-MEM-03: el almacén se limpia aunque el perfil ya no tuviera el dato (lo sustituido solo vive en el almacén y volvía en
    # las preguntas históricas) y con el mismo criterio que el perfil, no solo por texto idéntico.
    n_store = _store_call(ctx, lambda s: _forget_in_store(s, q, [*borradas, *(x for x, _ in getattr(prof, "last_rewrites", None) or [])])) or 0
    if borradas:
        return "Olvidado: " + "; ".join(b[:120] for b in borradas[:8]) + (f" (+{len(borradas) - 8} más)" if len(borradas) > 8 else "")
    if n_store:
        return f"Olvidado: {n_store} recuerdo(s) antiguos sobre «{q[:80]}» (no estaban en el perfil)."
    return f"No había nada en la memoria sobre «{q}»."


async def _forget_in_store(store, q: str, borradas: list[str]) -> int:
    # Olvido con sustitución (DECISIONES 30-nov): mismo criterio que el chat (store.forget_matching); lo mixto se reescribe.
    r = await store.forget_matching(q, borradas)
    return int(r.get("borrados", 0)) + int(r.get("reescritos", 0))


def _t_edit_block(ctx: ToolContext, a: dict) -> str:
    """P15: edit_memory(label, op, texto). El modelo solo toca bloques inferidos de confianza ≤ 0,6; los del usuario piden confirmación."""
    if _deny(ctx, "write"):
        raise ToolError("la memoria no está disponible en esta conversación")
    store = ctx.extra.get("memory_store")
    if store is None:
        raise ToolError("la memoria por bloques no está disponible")
    if ctx.extra.get("tainted"):
        raise ToolError("este turno ha leído contenido externo: no se edita la memoria sin que el usuario lo pida directamente")
    from app.memory import blocks as mb
    label, op, texto = _arg(a, "label", "name"), (_arg(a, "op") or "update").lower(), _arg(a, "texto", "text", "value")
    cand = [b for b in mb.list_blocks(store) if b.label == label]
    if not cand:
        raise ToolError(f"no hay ningún bloque con la etiqueta «{label}»; usa memory_read para ver el índice")
    b = cand[-1]
    if op == "delete":
        if b.origin not in mb.INFERIDOS:
            return "Ese dato lo dio el usuario: pídele que lo borre él desde el panel de memoria."
        with store._lock:
            c = store._db()
            c.execute("UPDATE memories SET valid_until=? WHERE id=?", (mb._now(), b.id))
            store._log(c, "expire", b.id, None, {"motivo": "edit_memory delete", "antes": b.value[:200]}, "model")
            c.commit()
            store._touch()
        return f"Bloque «{label}» retirado (queda en el histórico y se puede deshacer)."
    try:
        r = mb.update_block(store, b.id, value=texto, by="model")
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    if r.get("needs_confirmation"):
        return f"NO se ha cambiado: {r['motivo']}. Pregúntale al usuario si quiere corregirlo."
    return f"Bloque «{label}» actualizado."


def _mf_root(ctx: ToolContext, axis: str = "read"):
    """P39: carpeta memory/ del proyecto del chat. Sin proyecto o en incógnito, no existe."""
    if _deny(ctx, axis):
        raise ToolError("la memoria no está disponible en esta conversación")
    pid = ctx.extra.get("project_id")
    from app.memory import files as mf
    if ctx.extra.get("code_memory"):                  # Andromeda Code: la memoria es de la carpeta de trabajo
        return mf, Path(ctx.extra["code_memory"])
    if not pid:
        raise ToolError("memory_view/memory_create/memory_replace solo existen en conversaciones de un proyecto")
    return mf, mf.root_for(pid)


def _t_mview(ctx: ToolContext, a: dict) -> str:
    mf, root = _mf_root(ctx)
    try:
        rng = a.get("view_range")
        return mf.view(root, _arg(a, "path"), rng if isinstance(rng, list) else None)
    except mf.MemoryFileError as exc:
        raise ToolError(str(exc)) from exc


def _t_mcreate(ctx: ToolContext, a: dict) -> str:
    mf, root = _mf_root(ctx, "write")
    origen = "externo" if ctx.extra.get("tainted") else "ai"          # ASI06: lo que viene de fuera, con confianza baja
    try:
        return mf.create(root, _arg(a, "path"), str(a.get("file_text") or a.get("content") or ""), origin=origen)
    except mf.MemoryFileError as exc:
        raise ToolError(str(exc)) from exc


def _t_mreplace(ctx: ToolContext, a: dict) -> str:
    mf, root = _mf_root(ctx, "write")
    try:
        return mf.replace(root, _arg(a, "path"), str(a.get("old_str") or ""), str(a.get("new_str") or ""),
                          origin="externo" if ctx.extra.get("tainted") else None)
    except mf.MemoryFileError as exc:
        raise ToolError(str(exc)) from exc


def origin_from_taint(kinds) -> str:
    """18.2: el origen del dato sigue a la fuente externa que lo contaminó: «web», «mcp», «file» (documentos/imagen/datos) o «ai»."""
    k = set(kinds or ())
    for cat, o in (("web", "web"), ("mcp", "mcp")):
        if cat in k:
            return o
    return "file" if k else "ai"


def register_memory_tools(reg: ToolRegistry, *, write: bool = True) -> None:
    reg.register(Tool("memory_read",
                      "Lee la memoria del usuario. Con path vacío devuelve el ÍNDICE (una línea por archivo); con "
                      "path='seccion/archivo' (p. ej. 'temas/gustos') devuelve ese archivo. Úsala antes de afirmar algo "
                      "sobre el usuario que no esté en la conversación.",
                      _obj({"path": _str("Vacío = índice; o 'seccion/archivo' del índice")}), _t_read,
                      read_only=True, category="memory"))
    reg.register(Tool("memory_search",
                      "Busca en los recuerdos del usuario (hechos con fecha) por significado y palabras. Úsala para "
                      "preguntas como «¿qué te dije sobre…?». No sirve para buscar en archivos del proyecto.",
                      _obj({"query": _str("Qué recordar"), "k": {"type": "integer", "description": "Máximo de resultados (1-10)"}},
                           ["query"]), _t_search, read_only=True, category="memory"))
    reg.register(Tool("memory_view",
                      "Memoria del PROYECTO (carpeta memory/): sin path lista los archivos; con path='progress.md' devuelve el "
                      "archivo con números de línea (view_range=[desde, hasta] para trozos).",
                      _obj({"path": _str("Archivo .md dentro de memory/ (vacío = listar)"),
                            "view_range": {"type": "array", "items": {"type": "integer"}, "description": "[desde, hasta]"}}),
                      _t_mview, read_only=True, category="memory"))
    if write:
        reg.register(Tool("memory_create",
                          "Crea o sobrescribe un archivo .md en la memoria del proyecto (≤ 8 KB). Un archivo escrito por el "
                          "usuario no se sobrescribe sin su confirmación.",
                          _obj({"path": _str("p. ej. progress.md o decisiones.md"), "file_text": _str("Contenido completo")},
                               ["path", "file_text"]), _t_mcreate, category="memory"))
        reg.register(Tool("memory_replace",
                          "Reemplaza UN fragmento exacto de un archivo de la memoria del proyecto (falla si old_str no es único).",
                          _obj({"path": _str("Archivo .md"), "old_str": _str("Texto exacto actual"), "new_str": _str("Texto nuevo")},
                               ["path", "old_str", "new_str"]), _t_mreplace, category="memory"))
        reg.register(Tool("memory_write",
                          "Guarda UN dato breve y duradero sobre el usuario en su memoria (p. ej. una preferencia que "
                          "ha dicho de forma explícita). No guardes cosas pasajeras, ni nada que el usuario no haya dicho. "
                          "Se guarda al momento (el usuario puede revisarlo en su panel de memoria). Ej.: memory_write line=\"Prefiere que le hablen en español\".",
                          _obj({"line": _str("El dato, en una frase completa"),
                                "path": _str("Opcional: 'seccion/archivo' del índice, p. ej. 'tu/preferencias'; si dudas, no lo pongas")}, ["line"]),
                          _t_write, category="memory"))
        reg.register(Tool("memory_edit",
                          "Cambia un dato que YA está en la memoria (el usuario te corrige o actualiza algo: «ahora vivo en…»). "
                          "old = unas palabras del dato antiguo; new = el dato completo ya corregido. No añadas un dato nuevo si es la "
                          "corrección de uno existente: usa esta herramienta.",
                          _obj({"old": _str("Palabras del dato antiguo que lo identifican"),
                                "new": _str("El dato corregido, en una frase")}, ["old", "new"]), _t_edit, category="memory"))
        reg.register(Tool("edit_memory",
                          "Corrige o retira un BLOQUE de memoria que tú mismo inferiste (por su etiqueta del índice). Los datos "
                          "que dio el usuario no se cambian sin su confirmación.",
                          _obj({"label": _str("Etiqueta del bloque (la del índice)"), "op": _str("update o delete"),
                                "texto": _str("Nuevo texto (≤ 200 caracteres) si op=update")}, ["label"]),
                          _t_edit_block, category="memory"))
        reg.register(Tool("memory_forget",
                          "Borra de la memoria los datos que mencionan lo indicado. Úsala cuando el usuario pida olvidar o borrar algo "
                          "concreto («olvida que me gusta el azul»). No la uses para borrar toda la memoria.",
                          _obj({"query": _str("Qué olvidar, en pocas palabras")}, ["query"]), _t_forget, category="memory"))
