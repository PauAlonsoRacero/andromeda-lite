"""selftest_report.py — análisis automático y informe (Markdown + JSON) de la Prueba."""
from __future__ import annotations

import json
import time
from collections import Counter, defaultdict

from app.observability import diagnostics as diag
from app.diagnostics.selftest import FAIL, OK, SKIP, WARN, Run, data_dir

SEV = {"alta": 0, "media": 1, "baja": 2}


def _f(sev, area, title, evidence, suggestion=""):
    return {"sev": sev, "area": area, "title": title, "evidence": evidence, "suggestion": suggestion}


def analyze(run: Run, events: list[dict]) -> list[dict]:
    R = run.results
    out: list[dict] = []
    for r in R:
        if r["group"] in ("Barrido GET", "GET con parámetros", "Robustez entradas"):
            continue
        if r["status"] == FAIL:
            out.append(_f("alta", r["group"], f"Falla: {r['name']}", r["error"] or r["detail"], "Mirar los eventos de la consola de ese momento (están en el JSON)."))
    sw = [r for r in R if r["group"] == "Barrido GET" and r["pass"] == 1]
    e5 = [r["name"] for r in sw if r["status"] == FAIL]
    if e5:
        out.append(_f("alta", "Rutas", f"{len(e5)} rutas devuelven error 5xx", ", ".join(e5[:25]), "Excepción en el servidor: mirar la traza en la consola."))
    for g, tit, sug in (("GET con parámetros", "rutas GET fallan con 5xx al recibir parámetros/ids inventados", "Debe responder 404/422, no reventar."),
                        ("Robustez entradas", "operaciones revientan (5xx) con un cuerpo vacío", "Validar la entrada (Pydantic) antes de usarla.")):
        malas = [r["name"] for r in R if r["group"] == g and r["status"] == FAIL and r["pass"] == 1]
        if malas:
            out.append(_f("alta", g, f"{len(malas)} {tit}", ", ".join(malas[:25]), sug))
    aceptan = [r["name"] for r in R if r["group"] == "Robustez entradas" and r["status"] == WARN and r["pass"] == 1]
    if aceptan:
        out.append(_f("baja", "Robustez entradas", f"{len(aceptan)} operaciones aceptan cuerpo vacío pese a declarar campos obligatorios", ", ".join(aceptan[:15]), "Revisar el modelo Pydantic."))
    cob = (run.rec.resumen() if getattr(run, "rec", None) else None)
    if cob:
        if cob["sin_cubrir"]:
            out.append(_f("media", "Cobertura", f"{cob['sin_cubrir']} operaciones de la API siguen sin probarse ({cob['pct']} % cubierto)",
                          ", ".join(o["op"] for o in cob["detalle_sin_cubrir"][:20]), "Añadir un escenario en selftest_features.py."))
        malas5 = [f"{o['op']} ({o['errores_5xx']}×)" for o in cob["detalle_probadas"] if o.get("errores_5xx")]
        if malas5:
            out.append(_f("alta", "Rutas", f"{len(malas5)} operaciones devolvieron 5xx en algún momento", ", ".join(malas5[:20]), "Mirar la traza en la consola."))
    lentas = sorted([r for r in sw if r["ms"] > 1500], key=lambda r: -r["ms"])
    if lentas:
        out.append(_f("media", "Rutas", f"{len(lentas)} rutas GET tardan más de 1,5 s", "; ".join(f"{r['name']} {r['ms']} ms" for r in lentas[:12]), "Cachear o sacar del camino crítico."))
    raras = [f"{r['name']} ({r['metrics'].get('http')})" for r in sw if r["status"] == WARN and (r["metrics"].get("http") or 0) in (401, 403, 404, 405, 501, 503)]
    if raras:
        out.append(_f("baja", "Rutas", f"{len(raras)} rutas GET responden 401/403/404/405/503", ", ".join(raras[:30]), "Comprobar si son funciones apagadas a propósito o rutas rotas."))
    for r in R:
        m = r["metrics"]
        if r["group"] == "Modelos":
            if m.get("gen_tok_s") is not None and m["gen_tok_s"] < 5:
                out.append(_f("alta", "Modelos", f"{m.get('modelo')} genera solo {m['gen_tok_s']} tok/s", r["detail"], "Probablemente corre en CPU o no cabe en memoria: usar un nivel inferior o liberar VRAM."))
            if m.get("pct_en_gpu") is not None and m["pct_en_gpu"] < 95:
                out.append(_f("media", "Modelos", f"{m.get('modelo')} solo está {m['pct_en_gpu']}% en GPU", r["detail"], "Reducir num_ctx o elegir un modelo más pequeño."))
            if m.get("carga_ms", 0) > 20000 and r["pass"] == 1:
                out.append(_f("media", "Modelos", f"Carga lenta de {m.get('modelo')}: {m['carga_ms']} ms", "primera carga en frío", "Mantener cargado (keep_alive) y evitar cambios de modelo."))
            if m.get("razona_en_texto"):
                out.append(_f("media", "Modelos", f"{m.get('modelo')} deja el razonamiento en el texto", r["detail"], "Revisar el parámetro think / filtrar <think>."))
        if r["group"] == "Chat" and r["status"] == WARN:
            out.append(_f("alta" if "contenido" in r["detail"] else "media", "Chat", f"Chat «{r['name']}» no cumple lo esperado", f"{r['detail']} | respuesta: {str(m.get('respuesta', ''))[:160]!r}", "Revisar el prompt del sistema y el modelo usado."))
        if r["group"] == "Embeddings" and r["status"] in (WARN, FAIL):
            out.append(_f("media", "Embeddings", f"Embedding {r['name']}: {r['detail'] or r['error']}", "", "Reinstalar o elegir otro en Biblioteca → Embeddings."))
        if r["group"] == "Potencia" and r["status"] == WARN:
            out.append(_f("alta", "Potencia", r["name"], r["detail"], "El nivel elegido no usa el modelo esperado."))
    # sobrecoste de la app sobre el modelo directo
    corta = {r["metrics"].get("modelo"): r["ms"] for r in R if r["group"] == "Modelos" and r["name"].endswith("respuesta corta") and r["pass"] == run.passes}
    chats = [r for r in R if r["group"] == "Chat" and r["name"] == "OK literal" and r["pass"] == run.passes]
    if corta and chats and chats[0]["metrics"].get("total_ms"):
        base = min(corta.values())
        extra = chats[0]["metrics"]["total_ms"] - base
        if extra > 4000:
            out.append(_f("media", "Rendimiento", f"El chat tarda {extra} ms más que llamar al modelo directo", f"chat {chats[0]['metrics']['total_ms']} ms vs modelo {base} ms", "Prompt de sistema largo, memoria, clasificador o descarga/carga de modelos antes de responder."))
    # pasada 2 vs 1
    if run.passes > 1:
        p1 = {(r["group"], r["name"]): r for r in R if r["pass"] == 1 and r["group"] != "Barrido GET"}
        peor = []
        for r in R:
            a = p1.get((r["group"], r["name"])) if r["pass"] == 2 else None
            if a and r["ms"] > a["ms"] * 1.5 + 800 and r["status"] != SKIP:
                peor.append(f"{r['group']}·{r['name']}: {a['ms']}→{r['ms']} ms")
        if peor:
            out.append(_f("baja", "Rendimiento", "Pasos más lentos en la 2.ª pasada", "; ".join(peor[:10]), "Posible fuga, caché que se degrada o modelo descargado entre pasadas."))
    # eventos de consola
    cnt: Counter = Counter()
    for e in events:
        if e.get("level") in ("error", "warning", "warn") and e.get("category") not in ("prueba",) and not (e.get("category") in ("http", "red") and e.get("level") != "error"):
            cnt[(e.get("level"), e.get("category"), str(e.get("event"))[:110])] += 1
    for (lvl, cat, msg), n in cnt.most_common(12):
        out.append(_f("alta" if lvl == "error" else "baja", "Consola", f"[{cat}] {msg} (×{n})", "", "Evento registrado durante la prueba."))
    # recursos
    ss = run.sampler.samples if run.sampler else []
    if ss:
        if max((s.get("ram_pct", 0) for s in ss), default=0) > 90:
            out.append(_f("alta", "Recursos", "RAM del sistema por encima del 90 %", f"pico {max(s.get('ram_pct', 0) for s in ss)} %", "Cerrar apps o usar un modelo menor."))
        if max((s.get("gpu_temp_c") or 0 for s in ss), default=0) > 85:
            out.append(_f("media", "Recursos", "Temperatura de GPU > 85 °C", "", "Revisar ventilación."))
        llm_n = max((len([m for m in (s.get("ollama_models") or []) if "embed" not in m and "bge" not in m]) for s in ss), default=0)
        if llm_n > 1:
            out.append(_f("media", "Recursos", f"Hubo {llm_n} LLM cargados a la vez", "Lite debe tener uno", "Revisar single_model.ensure en el camino que cargó el segundo."))
    sk = [f"{r['group']}·{r['name']}: {r['detail']}" for r in R if r["status"] == SKIP and r["group"] != "Barrido GET"]
    if sk:
        out.append(_f("baja", "Cobertura", f"{len(sk)} pasos no se pudieron probar", " | ".join(sk[:10]), "Instalar lo que falta y repetir."))
    out.append(_f("baja", "Cobertura", "Qué NO cubre esta prueba", "La interfaz gráfica (clics, animaciones, pantallas), voz, cámara/imágenes generadas y los conectores externos.", "Usa la app a mano para esas partes y manda capturas."))
    vistos: dict = {}
    for f in out:
        k = (f["area"], f["title"])
        if k in vistos:
            vistos[k]["veces"] = vistos[k].get("veces", 1) + 1
        else:
            f["veces"] = 1
            vistos[k] = f
    return sorted(vistos.values(), key=lambda f: SEV[f["sev"]])


def _tabla(rows, cols):
    if not rows:
        return "_sin datos_\n"
    h = "| " + " | ".join(c for c, _ in cols) + " |\n|" + "---|" * len(cols) + "\n"
    return h + "".join("| " + " | ".join(str(g(r) if callable(g) else r.get(g, "")).replace("|", "/").replace("\n", " ") for _, g in cols) + " |\n" for r in rows)


def markdown(run: Run, findings: list[dict], events: list[dict]) -> str:
    R = run.results
    c = Counter(r["status"] for r in R)
    dur = (run.finished or time.time()) - run.started
    L = [f"# Informe de la Prueba de Andromeda — {run.id}",
         f"Estado: **{run.status}** · alcance: {run.scope} · pasadas: {run.passes} · duración {dur / 60:.1f} min · pasos {len(R)} (✔ {c[OK]} · ⚠ {c[WARN]} · ✖ {c[FAIL]} · ⏭ {c[SKIP]})\n"]
    e = run.env
    L.append("## Entorno\n" + "\n".join(f"- {k}: {v}" for k, v in e.items() if k != "variables"))
    if e.get("variables"):
        L.append("- variables ANDROMEDA_*: " + ", ".join(f"{k}={v}" for k, v in e["variables"].items()))
    L.append("\n## Hallazgos (por prioridad)\n" + ("\n".join(f"{i}. **[{f['sev']}] {f['area']}** — {f['title']}" + (f" (en {f['veces']} pasadas/pasos)" if f.get("veces", 1) > 1 else "") + (f"\n   - Evidencia: {f['evidence']}" if f['evidence'] else "") + (f"\n   - Sugerencia: {f['suggestion']}" if f['suggestion'] else "")
                                                 for i, f in enumerate(findings, 1)) or "Sin hallazgos."))
    mod = [r for r in R if r["group"] == "Modelos" and r["metrics"].get("modelo") and "tamano_gb" not in r["metrics"]]
    L.append("\n## Rendimiento de modelos (llamada directa a Ollama)\n" + _tabla(mod, [("pasada", "pass"), ("modelo", lambda r: r["metrics"]["modelo"]), ("prueba", lambda r: r["name"].split(" · ")[-1]), ("estado", "status"),
             ("total ms", lambda r: r["metrics"].get("total_ms")), ("carga ms", lambda r: r["metrics"].get("carga_ms")), ("tok prompt", lambda r: r["metrics"].get("prompt_tokens")),
             ("tok gen", lambda r: r["metrics"].get("gen_tokens")), ("prompt tok/s", lambda r: r["metrics"].get("prompt_tok_s")), ("gen tok/s", lambda r: r["metrics"].get("gen_tok_s")),
             ("GPU máx %", lambda r: r["recursos"].get("gpu_util", {}).get("max")), ("W medio", lambda r: r["recursos"].get("gpu_power_w", {}).get("avg")), ("CPU máx %", lambda r: r["recursos"].get("cpu", {}).get("max"))]))
    vr = [r for r in R if r["group"] == "Modelos" and "tamano_gb" in r["metrics"]]
    L.append("\n## Memoria de los modelos\n" + _tabla(vr, [("pasada", "pass"), ("modelo", lambda r: r["metrics"]["modelo"]), ("GB", lambda r: r["metrics"]["tamano_gb"]), ("en VRAM GB", lambda r: r["metrics"]["en_vram_gb"]), ("% en GPU", lambda r: r["metrics"]["pct_en_gpu"])]))
    em = [r for r in R if r["group"] == "Embeddings" and r["metrics"].get("dim")]
    L.append("\n## Embeddings\n" + _tabla(em, [("pasada", "pass"), ("modelo", lambda r: r["metrics"]["modelo"]), ("estado", "status"), ("dim", lambda r: r["metrics"]["dim"]), ("ms/texto", lambda r: r["metrics"]["ms_por_texto"]),
             ("cos similar", lambda r: r["metrics"]["cos_similar"]), ("cos ajeno", lambda r: r["metrics"]["cos_ajeno"]), ("cos es↔en", lambda r: r["metrics"]["cos_entre_idiomas"]), ("en uso", lambda r: r["metrics"]["en_uso"])]))
    ch = [r for r in R if r["group"] in ("Chat", "Potencia") and r["metrics"].get("total_ms")]
    L.append("\n## Chat y potencia de extremo a extremo\n" + _tabla(ch, [("pasada", "pass"), ("prueba", lambda r: f"{r['group']}·{r['name']}"), ("estado", "status"), ("1.er token ms", lambda r: r["metrics"].get("ttft_ms")),
             ("total ms", lambda r: r["metrics"].get("total_ms")), ("modelo", lambda r: ",".join(r["metrics"].get("modelos") or []) or r["metrics"].get("usado", "")), ("respuesta", lambda r: str(r["metrics"].get("respuesta", ""))[:90])]))
    fn = [r for r in R if r["group"] not in ("Barrido GET", "GET con parámetros", "Robustez entradas", "Modelos", "Embeddings", "Chat", "Potencia")]
    L.append("\n## Resto de escenarios\n" + _tabla(fn, [("pasada", "pass"), ("grupo", "group"), ("paso", "name"), ("estado", "status"), ("ms", "ms"), ("detalle", lambda r: (r["error"] or r["detail"])[:160])]))
    sw = sorted([r for r in R if r["group"] == "Barrido GET" and r["pass"] == 1], key=lambda r: -r["ms"])
    L.append(f"\n## Barrido de rutas GET (pasada 1): {len(sw)} rutas · las 20 más lentas\n" + _tabla(sw[:20], [("ruta", "name"), ("estado", "status"), ("HTTP", lambda r: r["metrics"].get("http")), ("ms", "ms"), ("bytes", lambda r: r["metrics"].get("bytes"))]))
    cob = run.rec.resumen() if getattr(run, "rec", None) else None
    if cob:
        L.append(f"\n## Cobertura de la API: {cob['probadas']} de {cob['total'] - cob['omitidas']} operaciones evaluables ({cob['pct']} %) · {cob['omitidas']} omitidas a propósito · {cob['sin_cubrir']} sin cubrir (total {cob['total']})")
        L.append("\n### Sin cubrir\n" + ("\n".join(f"- {o['op']}" for o in cob["detalle_sin_cubrir"]) or "Ninguna."))
        L.append("\n### Omitidas a propósito (y por qué)\n" + _tabla(cob["detalle_omitidas"], [("operación", "op"), ("motivo", "motivo")]))
        top = sorted(cob["detalle_probadas"], key=lambda o: -(o.get("ms_p95") or 0))[:25]
        L.append("\n### Latencia por operación (las 25 con p95 más alto)\n" + _tabla(top, [("operación", "op"), ("llamadas", "n"), ("medio ms", lambda o: o.get("ms_medio")), ("p95 ms", lambda o: o.get("ms_p95")), ("máx ms", lambda o: o.get("ms_max")), ("códigos", lambda o: o["codigos"])]))
    ss = run.sampler.samples if run.sampler else []
    if ss:
        def agg(k):
            v = [s[k] for s in ss if s.get(k) is not None]
            return f"media {sum(v) / len(v):.1f} · pico {max(v):.1f}" if v else "n/d"
        L.append("\n## Recursos durante toda la prueba\n" + "\n".join(f"- {n}: {agg(k)}" for n, k in [("CPU %", "cpu"), ("RAM usada GB", "ram_used_gb"), ("RAM de la app GB", "app_rss_gb"), ("VRAM de Ollama GB", "ollama_vram_gb"),
                                                                                                        ("GPU %", "gpu_util"), ("GPU memoria GB", "gpu_mem_used_gb"), ("GPU consumo W", "gpu_power_w"), ("GPU °C", "gpu_temp_c")]))
        if not any(s.get("gpu_util") is not None for s in ss):
            L.append("- GPU/consumo: no medible aquí (sin nvidia-smi; en Mac Apple Silicon el consumo exige `powermetrics` con sudo).")
    ev = [x for x in events if x.get("level") in ("error", "warning", "warn") and x.get("category") != "prueba"]
    L.append(f"\n## Avisos y errores de la consola durante la prueba ({len(ev)})\n" + "\n".join(f"- [{x.get('level')}/{x.get('category')}] {str(x.get('event'))[:160]} {str(x.get('detail') or '')[:140]}" for x in ev[:40]))
    L.append("\n---\nGenerado por la Prueba automática. Honestidad: mide el backend; no ve la interfaz gráfica. El JSON adjunto tiene cada paso con todas sus métricas.")
    return "\n".join(L)


def save(run: Run) -> dict:
    ev = [e for e in diag.get_events(since_seq=run.diag_since)]
    findings = analyze(run, ev)
    d = data_dir()
    d.mkdir(parents=True, exist_ok=True)
    base = d / f"prueba-{run.id}"
    ss = run.sampler.samples if run.sampler else []
    step = max(1, len(ss) // 600)
    doc = {"id": run.id, "estado": run.status, "alcance": run.scope, "pasadas": run.passes, "duracion_s": round((run.finished or time.time()) - run.started, 1),
           "entorno": run.env, "hallazgos": findings, "cobertura": (run.rec.resumen() if getattr(run, "rec", None) else None), "pasos": run.results, "muestras_recursos": ss[::step],
           "eventos_consola": [{k: e.get(k) for k in ("seq", "ts", "category", "level", "event", "detail", "duration_ms")} for e in ev if e.get("category") != "prueba"][:500], "error": run.error}
    base.with_suffix(".json").write_text(json.dumps(doc, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    base.with_suffix(".md").write_text(markdown(run, findings, ev), encoding="utf-8")
    return {"md": str(base.with_suffix(".md")), "json": str(base.with_suffix(".json"))}
