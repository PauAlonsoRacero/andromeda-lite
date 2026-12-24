"""selftest_scenarios.py — modelos, embeddings, memoria, RAG, archivos, código, búsqueda, chat, niveles y agente."""
from __future__ import annotations

import asyncio
import math
import tempfile
import time
from pathlib import Path

from app.diagnostics.selftest import FAIL, OK, SKIP, TAG, WARN, Skip
from app.diagnostics.selftest_steps import _DIAS, Ctx, idioma

SHORT = "Responde solo con la palabra OK."
LONG = "Explica en español, en unas 120 palabras, qué es un índice en una base de datos y cuándo conviene crearlo."
FILLER = ("La aplicación registra cada petición con su duración, su estado y su tamaño para poder detectar cuellos de botella. " * 90)


async def _generate(x: Ctx, model: str, prompt: str, n: int) -> dict:
    """Llamada directa a Ollama (sin pasar por la app): mide carga, tokens y velocidades reales del modelo."""
    # B1: mismas opciones que el chat (num_ctx por hardware, hilos…) y el perfil de carga fijo (num_ctx, keep_alive):
    # si no, el modelo se carga con otro contexto y las huellas de «memoria (VRAM)» no son las del chat real.
    from app.providers.inference_tuning import options_from_hardware
    from app.providers.load_profile import PROFILES
    hw = getattr(getattr(getattr(x.run, "app", None), "state", None), "hardware", None)
    opciones, keep_alive = PROFILES.apply(model, options_from_hardware({"num_predict": n, "temperature": 0.2}, hw))
    body = {"model": model, "stream": False, "keep_alive": keep_alive, "messages": [{"role": "user", "content": prompt}],
            "options": opciones}
    r = await x.ollama("POST", "/api/chat", json={**body, "think": False})
    if r.status_code == 400 and "think" in r.text.lower():        # el modelo no admite «think»
        r = await x.ollama("POST", "/api/chat", json=body)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    d = r.json()
    ns = 1e9
    pe, ev = d.get("prompt_eval_count", 0), d.get("eval_count", 0)
    ped, evd = d.get("prompt_eval_duration", 0) / ns, d.get("eval_duration", 0) / ns
    text = (d.get("message") or {}).get("content", "")
    return {"respuesta": text[:300], "vacia": not text.strip(), "total_ms": round(d.get("total_duration", 0) / 1e6),
            "carga_ms": round(d.get("load_duration", 0) / 1e6), "prompt_tokens": pe, "gen_tokens": ev,
            "prompt_tok_s": round(pe / ped, 1) if ped else None, "gen_tok_s": round(ev / evd, 1) if evd else None,
            "razona_en_texto": "<think>" in text.lower()}


async def modelos(x: Ctx) -> None:
    run = x.run
    if not x.ollama_ok or not x.llms:
        await run.step("Modelos", "Sin LLM instalado", lambda: _skip("Ollama apagado o sin modelos"))
        return
    from app.providers import single_model as sm
    targets = x.llms if run.scope == "completa" else [next((m for m in x.llms if m["name"] == x.active), x.llms[0])]
    run.total_est += len(targets) * (4 if run.scope == "completa" else 2)
    for m in targets:
        name = m["name"]
        await sm.ensure(x.base, name, force=True)

        def mk(prompt, n, label, warm_tps=5.0):
            async def f():
                r = await _generate(x, name, prompt, n)
                st = OK
                notas = []
                if r["vacia"]:
                    st, notas = WARN, ["respuesta vacía"]
                if r["gen_tok_s"] is not None and r["gen_tok_s"] < warm_tps:
                    st = WARN
                    notas.append(f"solo {r['gen_tok_s']} tok/s")
                if r["razona_en_texto"]:
                    st = WARN
                    notas.append("el razonamiento se cuela en el texto")
                if label.startswith("larga") and idioma(r["respuesta"]) == "en":
                    st = WARN
                    notas.append("respondió en inglés a una pregunta en español")
                return {"status": st, "modelo": name, **r, "detail": f"{r['gen_tokens']} tok · {r['gen_tok_s']} tok/s · carga {r['carga_ms']} ms" + (" · " + ", ".join(notas) if notas else "")}
            return f
        await run.step("Modelos", f"{name} · respuesta corta", mk(SHORT, 24, "corta"), timeout=400)
        await run.step("Modelos", f"{name} · respuesta larga", mk(LONG, 260, "larga"), timeout=400)
        if run.scope == "completa":
            await run.step("Modelos", f"{name} · contexto largo", mk(FILLER + "\n\nResume lo anterior en una frase.", 40, "contexto", 1.0), timeout=600)

        async def vram(name=name, gb=m.get("size", 0) / 1e9):
            cur = await sm.loaded(x.base)
            it = next((i for i in cur["llms"] if i["nombre"].split(":")[0] == name.split(":")[0]), None)
            if not it:
                raise Skip("el modelo ya no está cargado")
            pct = round(100 * it["en_vram_gb"] / it["tamano_gb"]) if it["tamano_gb"] else None
            st = WARN if pct is not None and pct < 95 else OK
            return {"status": st, "modelo": name, "tamano_gb": it["tamano_gb"], "en_vram_gb": it["en_vram_gb"], "pct_en_gpu": pct,
                    "detail": f"{it['tamano_gb']} GB cargado, {pct}% en GPU" + (" — parte corre en CPU (lento)" if st == WARN else "")}
        await run.step("Modelos", f"{name} · memoria (VRAM)", vram, timeout=15)
    if x.active:
        await sm.ensure(x.base, x.active, force=True)


async def _skip(msg):
    raise Skip(msg)


def _cos(a, b) -> float:
    return sum(p * q for p, q in zip(a, b, strict=True))


async def embeddings(x: Ctx) -> None:
    run = x.run
    from app.memory import embeddings as emb
    store = getattr(run.app.state, "memory_store", None)
    activo = getattr(getattr(store, "embed", None), "model", None)
    nombres = [m["name"] for m in x.embeds] if run.scope == "completa" else [n for n in [activo] if n]
    if not nombres:
        await run.step("Embeddings", "Sin modelo de embeddings", lambda: _skip("no hay ninguno instalado"))
        return
    run.total_est += len(nombres)
    pares = ["El gato duerme en el sofá.", "Un felino descansa sobre el sillón.", "La bolsa cayó un tres por ciento ayer.",
             "I prefer to talk in English.", "Prefiero que me hables en castellano.", "Mi base de datos usa PostgreSQL.",
             "El servidor PostgreSQL guarda mis datos.", "Receta de tortilla de patatas."]
    for n in nombres:
        async def f(n=n):
            c = emb.EmbedClient(x.base, n)
            t = time.perf_counter()
            vs = await c.embed_batch(pares, "document")
            ms = round((time.perf_counter() - t) * 1000)
            if not all(v is not None for v in vs):
                raise RuntimeError(f"no devolvió vectores ({c.last_error or 'sin motivo'})")
            q = await c.embed_one("¿dónde descansa el gato?", "query")
            dim = len(vs[0])
            norm_ok = all(abs(math.sqrt(_cos(v, v)) - 1) < 0.02 for v in vs)
            similar, ajeno = _cos(vs[0], vs[1]), _cos(vs[0], vs[2])
            rank_ok = _cos(q, vs[0]) > _cos(q, vs[2])
            idioma_ok = _cos(vs[3], vs[4]) > 0.3                         # mismo asunto en dos idiomas debería acercarse
            st = OK if (norm_ok and similar > ajeno and rank_ok) else FAIL
            if st == OK and not idioma_ok:
                st = WARN
            return {"status": st, "modelo": n, "dim": dim, "lote_8_ms": ms, "ms_por_texto": round(ms / len(pares)), "normalizado": norm_ok,
                    "cos_similar": round(similar, 3), "cos_ajeno": round(ajeno, 3), "cos_entre_idiomas": round(_cos(vs[3], vs[4]), 3),
                    "ranking_correcto": rank_ok, "en_uso": bool(activo) and emb.full_name(activo) == emb.full_name(n),
                    "detail": f"{dim} d · {round(ms / len(pares))} ms/texto · similar {similar:.2f} vs ajeno {ajeno:.2f}" + ("" if idioma_ok else " · pobre entre idiomas")}
        await run.step("Embeddings", n, f, timeout=120)


async def memoria(x: Ctx) -> None:
    run = x.run
    from app.memory.store import SemanticMemoryStore
    store = getattr(run.app.state, "memory_store", None)

    async def temporal():
        d = tempfile.mkdtemp(prefix="andromeda-selftest-")
        s = SemanticMemoryStore(db_path=str(Path(d) / "m.db"), ollama_url=x.base, embed_model=getattr(getattr(store, "embed", None), "model", None))
        for t in ["I prefer to talk in english", "Prefiero que me hables en castellano.", "Prefiero hablar en inglés.", "ME GUSTA EL INGLÉS.",
                  "Vivo en Badalona", "Trabajo con PostgreSQL"]:
            await s.add_fact(t)
        filas = [r["content"] for r in await s.list_all()]
        idiomas = [f for f in filas if "hablen" in f.lower() or "hables" in f.lower() or "hablar" in f.lower()]
        lex = any("Badalona" in h.get("content", "") for h in await s.search("Badalona", k=3))
        sem = any("Badalona" in h.get("content", "") for h in await s.search("¿dónde vive?", k=3))
        ok = len(idiomas) == 1 and "inglés" in idiomas[0].lower() and not any(f.isupper() for f in filas) and lex
        st = OK if ok and sem else (WARN if ok else FAIL)
        # Motivo REAL: o el modelo no devolvió vectores, o devolvió vectores y la búsqueda no encontró el hecho.
        _v = await s.embed.embed_one("¿dónde vive?", "query")
        sin_emb = (s.embed.last_error or "sin modelo de embeddings") if _v is None else f"con {s.embed.model} hay vectores pero no encontró «Badalona»"
        return {"status": st, "hechos": filas, "busqueda_palabras": lex, "busqueda_semantica": sem, "ordenes_de_idioma": len(idiomas),
                "detail": f"{len(filas)} hechos; órdenes de idioma={len(idiomas)} (debe ser 1); búsqueda por palabras {'OK' if lex else 'FALLA'}; por significado {'OK' if sem else 'NO (' + sin_emb + ')'}"}
    await run.step("Memoria", "Almacén temporal: contradicciones, gritos y búsqueda", temporal, timeout=120)

    async def api():
        if store is None:
            raise Skip("sin almacén de memoria")
        marca = f"zzselftest dato de prueba {int(time.time())} sobre cafeteras"        # sin guiones bajos: clean_fact los recorta
        r = await x.c.post("/api/memory", json={"content": marca, "source": "selftest"})
        if r.status_code != 200:
            raise RuntimeError(f"guardar: HTTP {r.status_code}")
        mid = r.json().get("id")
        t = time.perf_counter()
        b = await x.c.get("/api/memory/search", params={"q": "cafeteras de prueba"})
        ms = round((time.perf_counter() - t) * 1000)
        enc = "zzselftest" in b.text
        if mid:
            await x.c.delete(f"/api/memory/{mid}")
        quedan = "zzselftest" in (await x.c.get("/api/memory/list")).text
        return {"status": OK if enc and not quedan else FAIL, "busqueda_ms": ms, "encontrado": enc, "borrado": not quedan,
                "detail": f"guardar→buscar {'OK' if enc else 'NO'}→borrar {'OK' if not quedan else 'NO'} ({ms} ms)"}
    await run.step("Memoria", "API real: guardar, buscar y borrar un dato etiquetado", api, timeout=60)

    async def estado():
        if store is None:
            raise Skip("sin almacén")
        st = store.embeddings_status() if hasattr(store, "embeddings_status") else {}
        bad = st.get("pending", 0) > 0 or bool(st.get("error"))
        return {"status": WARN if bad else OK, **st, "detail": f"{st.get('indexed', '?')}/{st.get('facts', '?')} indexados" + (f" · error: {st['error']}" if st.get("error") else "")}
    await run.step("Memoria", "Estado del índice de embeddings", estado, timeout=20)


async def servicios(x: Ctx) -> None:
    run = x.run

    async def rag():
        r = await x.c.post("/api/rag/documents", json={"id": f"{TAG}doc", "text": "La cafetera italiana usa presión de vapor. El espresso se hace con una bomba de 9 bares."})
        if r.status_code == 503:
            raise Skip("RAG no disponible")
        t = time.perf_counter()
        q = await x.c.get("/api/rag/query", params={"q": "¿cuántos bares tiene el espresso?", "k": 2})
        ms = round((time.perf_counter() - t) * 1000)
        ok = any("bares" in h.get("text", "") for h in q.json().get("results", []))
        await x.c.delete(f"/api/rag/documents/{TAG}doc")
        return {"status": OK if ok else FAIL, "consulta_ms": ms, "detail": f"consulta {ms} ms, {'encuentra' if ok else 'NO encuentra'} el fragmento"}
    await run.step("Documentos (RAG)", "Indexar, consultar y borrar", rag, timeout=60)

    async def archivos():
        p = f"{TAG}/prueba.txt"
        w = await x.c.post("/api/files/write", json={"path": p, "content": "hola selftest", "overwrite": True})
        if w.status_code != 200:
            raise RuntimeError(f"escribir: HTTP {w.status_code} {w.text[:120]}")
        rd = await x.c.get("/api/files/read", params={"path": p})
        ok = "hola selftest" in rd.text
        w2 = await x.c.post("/api/files/write", json={"path": p, "content": "hola v2", "overwrite": True})
        vs = await x.c.get("/api/files/versions", params={"path": p})
        d = await x.c.post("/api/files/delete", json={"path": TAG, "permanent": True, "confirm": True})
        return {"status": OK if ok and w2.status_code == 200 and d.status_code == 200 else FAIL,
                "versiones": vs.status_code, "detail": f"escribir/leer {'OK' if ok else 'NO'}, versiones HTTP {vs.status_code}, borrar HTTP {d.status_code}"}
    await run.step("Archivos", "Escribir, leer, versionar y borrar", archivos, timeout=60)

    async def codigo():
        t = time.perf_counter()
        r = await x.c.post("/api/sandbox/run", json={"code": "print(sum(range(101)))", "language": "python", "timeout": 15})
        ms = round((time.perf_counter() - t) * 1000)
        ok = r.status_code == 200 and "5050" in r.text
        return {"status": OK if ok else FAIL, "run_ms": ms, "detail": f"python en el sandbox: {'5050 OK' if ok else 'HTTP ' + str(r.status_code) + ' ' + r.text[:120]} ({ms} ms)"}
    await run.step("Código", "Ejecutar Python en el sandbox", codigo, timeout=60)

    async def web():
        from app.core import web_search
        from app.security.netpolicy import policy
        t = time.perf_counter()
        res = await web_search.search_web("precio audi tt mk3 segunda mano")
        ms = round((time.perf_counter() - t) * 1000)
        x.search_ok = bool(res)
        if not res:
            return {"status": WARN, "ms": ms, "motor": web_search._ultimo_motor_ok, "detail": f"0 resultados en {ms} ms (¿sin conexión, bloqueo 202 o buscadores desactivados?)"}
        return {"status": OK, "ms": ms, "resultados": len(res), "motor": web_search._ultimo_motor_ok, "primero": res[0].get("url"),
                "detail": f"{len(res)} resultados en {ms} ms (motor {web_search._ultimo_motor_ok})"}
    await run.step("Búsqueda web", "Buscar en internet", web, timeout=60)
