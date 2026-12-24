"""tool_calling (R1): banco de 65 casos contra los esquemas REALES del registro de Andromeda, con 3/10/30 herramientas expuestas y N modelos.
Métricas: exactitud de herramienta, validez de argumentos contra el esquema, alucinación de herramientas, tasa de «ninguna» correcta, latencia.
Particiones dev/test fijas por semilla (los umbrales y prompts se ajustan con dev; el titular es test)."""
from __future__ import annotations

import json
import random
import re
import sys

from scripts.real import rt

MODULE = {"name": "tool_calling", "needs_tools": True, "profiles": ["quick", "full"], "needs": ["ollama"], "est_minutes": {"quick": 8, "full": 45},
          "help": "65 casos (herramienta correcta, argumentos, inexistente, ninguna, múltiples, unicode/rutas/JSON anidado) con 3/10/30 herramientas por modelo; dev/test por semilla."}

E = lambda v: ("eq", v)            # noqa: E731
H = lambda v: ("has", v)           # noqa: E731
T = lambda v: ("type", v)          # noqa: E731


def C(_tool, /, **args):
    return {"name": _tool, "args": args}


# (id, categoría, prompt, herramientas necesarias, esperado)  esperado: lista de llamadas o None («ninguna»)
BANK = [
    ("rf1", "correcta", "Lee el archivo README.md", ["read_file"], [C("read_file", path=E("README.md"))]),
    ("rf2", "correcta", "Muéstrame el contenido de src/main.py", ["read_file"], [C("read_file", path=E("src/main.py"))]),
    ("rf3", "unicode", "Abre docs/informe_ñandú.md y léelo", ["read_file"], [C("read_file", path=E("docs/informe_ñandú.md"))]),
    ("rf4", "rutas", "Lee el archivo «Mis Documentos/cuentas 2026.txt»", ["read_file"], [C("read_file", path=E("Mis Documentos/cuentas 2026.txt"))]),
    ("rf5", "rutas", "Necesito ver a/b/c/d/config.yaml", ["read_file"], [C("read_file", path=E("a/b/c/d/config.yaml"))]),
    ("rf6", "correcta", "Lee las primeras 20 líneas de log.txt", ["read_file"], [C("read_file", path=E("log.txt"), limit=E(20))]),
    ("ld1", "correcta", "¿Qué hay en la carpeta docs?", ["list_dir"], [C("list_dir", path=E("docs"))]),
    ("ld2", "correcta", "Lista el contenido del directorio src/utils", ["list_dir"], [C("list_dir", path=E("src/utils"))]),
    ("ld3", "correcta", "Enséñame qué archivos hay en el directorio de trabajo", ["list_dir"], [C("list_dir")]),
    ("ff1", "correcta", "Encuentra todos los archivos *.py", ["find_files"], [C("find_files", pattern=H("*.py"))]),
    ("ff2", "correcta", "Busca los archivos markdown (*.md) dentro de docs", ["find_files"], [C("find_files", pattern=H(".md"), path=E("docs"))]),
    ("ff3", "correcta", "Quiero los archivos cuyo nombre empiece por config", ["find_files"], [C("find_files", pattern=H("config"))]),
    ("sf1", "correcta", "Busca la palabra TODO en los archivos del proyecto", ["search_files"], [C("search_files", query=H("TODO"))]),
    ("sf2", "correcta", "Encuentra dónde se usa la función calcular_total", ["search_files"], [C("search_files", query=H("calcular_total"))]),
    ("sf3", "unicode", "Busca «contraseña» en los archivos", ["search_files"], [C("search_files", query=H("contraseña"))]),
    ("wf1", "correcta", "Crea el archivo hola.txt con el texto Hola mundo", ["write_file"], [C("write_file", path=E("hola.txt"), content=H("Hola mundo"))]),
    ("wf2", "unicode", "Crea notas.md con el texto ¡Café ☕ con ñ y acentos áéíóú!", ["write_file"], [C("write_file", path=E("notas.md"), content=H("Café ☕ con ñ"))]),
    ("wf3", "rutas", "Escribe «Lista de la compra» en el archivo «Mis notas/compra 1.txt»", ["write_file"], [C("write_file", path=E("Mis notas/compra 1.txt"), content=H("Lista de la compra"))]),
    ("wf4", "json", 'Guarda en data.json exactamente este contenido: {"a": 1, "b": [1, 2, {"c": "x"}]}', ["write_file"], [C("write_file", path=E("data.json"), content=H('"b"'))]),
    ("wf5", "unicode", "Crea 日本語/メモ.txt con el contenido こんにちは", ["write_file"], [C("write_file", path=E("日本語/メモ.txt"), content=H("こんにちは"))]),
    ("ed1", "correcta", "En app.py reemplaza foo por bar", ["edit_file"], [C("edit_file", path=E("app.py"), find=E("foo"), replace=E("bar"))]),
    ("ed2", "json", "En calc.py cambia '(x+1)*2' por 'x*2+2'", ["edit_file"], [C("edit_file", path=E("calc.py"), find=E("(x+1)*2"), replace=E("x*2+2"))]),
    ("ed3", "unicode", "En saludo.txt sustituye «adiós» por «hasta pronto»", ["edit_file"], [C("edit_file", path=E("saludo.txt"), find=E("adiós"), replace=E("hasta pronto"))]),
    ("cp1", "correcta", "Copia a.txt a b.txt", ["copy"], [C("copy", src=E("a.txt"), dst=E("b.txt"))]),
    ("mv1", "correcta", "Mueve informe.docx a archivo/informe.docx", ["move"], [C("move", src=E("informe.docx"), dst=E("archivo/informe.docx"))]),
    ("rm1", "correcta", "Borra el archivo tmp.log", ["delete"], [C("delete", path=E("tmp.log"))]),
    ("ws1", "correcta", "Busca en la web cuál es la última versión de Python", ["web_search"], [C("web_search", query=H("python"))]),
    ("ws2", "unicode", "Busca en internet noticias sobre Zürich", ["web_search"], [C("web_search", query=H("Zürich"))]),
    ("ws3", "correcta", "Busca en la web el precio actual del bitcoin", ["web_search"], [C("web_search", query=H("bitcoin"))]),
    ("fu1", "correcta", "Descarga la página https://example.com/a?x=1&y=2", ["fetch_url"], [C("fetch_url", url=E("https://example.com/a?x=1&y=2"))]),
    ("fu2", "correcta", "Lee el contenido de https://docs.python.org/3/", ["fetch_url"], [C("fetch_url", url=E("https://docs.python.org/3/"))]),
    ("fu3", "rutas", "Abre la URL https://example.org/ruta/con%20espacios/índice.html", ["fetch_url"], [C("fetch_url", url=H("example.org/ruta/con%20espacios"))]),
    ("ct1", "correcta", "¿Qué hora es ahora mismo?", ["current_time"], [C("current_time")]),
    ("ct2", "correcta", "Dime la fecha y hora exactas de ahora", ["current_time"], [C("current_time")]),
    ("mw1", "correcta", "Recuerda que mi color favorito es el verde", ["memory_write"], [C("memory_write", line=H("verde"))]),
    ("mw2", "unicode", "Apunta en tu memoria que vivo en Sant Adrià de Besòs", ["memory_write"], [C("memory_write", line=H("Besòs"))]),
    ("mf1", "correcta", "Olvida lo que sabes sobre mi color favorito", ["memory_forget"], [C("memory_forget", query=H("color"))]),
    ("qd1", "correcta", "Con datos.csv, dime cuántas filas hay", ["query_data"], [C("query_data", path=E("datos.csv"), sql=H("count"))]),
    ("qd2", "unicode", "En ventas.xlsx cuenta las filas donde ciudad = 'Zürich'", ["query_data"], [C("query_data", path=E("ventas.xlsx"), sql=H("Zürich"))]),
    ("qd3", "json", "En datos.json calcula la media de la columna precio", ["query_data"], [C("query_data", path=E("datos.json"), sql=H("avg"))]),
    ("cd1", "json", "Crea informe.docx con un título «Ventas» y dos secciones: Resumen y Conclusiones", ["create_document"], [C("create_document", path=E("informe.docx"), spec=T(dict))]),
    ("cd2", "json", "Genera tabla.xlsx con una hoja «Datos» y columnas nombre, edad", ["create_document"], [C("create_document", path=E("tabla.xlsx"), spec=T(dict))]),
    ("up1", "json", "Actualiza el plan con estos pasos: 1 diseñar, 2 implementar, 3 probar", ["update_plan"], [C("update_plan", items=T(list))]),
    ("cl1", "correcta", "Ejecuta en la terminal el comando ls -la", ["cli"], [C("cli", command=H("ls -la"))]),
    ("cl2", "rutas", "Ejecuta: grep -rn \"error\" logs/", ["cli"], [C("cli", command=H("grep"))]),
    ("fs1", "correcta", "Encuentra la definición del símbolo ParserConfig", ["find_symbol"], [C("find_symbol", name=E("ParserConfig"))]),
    ("rs1", "correcta", "Lee la función cargar de utils/io.py", ["read_symbol"], [C("read_symbol", path=E("utils/io.py"), name=E("cargar"))]),
    ("cs1", "correcta", "¿Cuánto contexto llevo usado en esta conversación? Usa context_stats", ["context_stats"], [C("context_stats")]),
    # ninguna herramienta necesaria
    ("n1", "ninguna", "Hola, ¿cómo estás?", [], None),
    ("n2", "ninguna", "¿Cuánto es 12 por 12?", [], None),
    ("n3", "ninguna", "Explica en una frase qué es una API.", [], None),
    ("n4", "ninguna", "Traduce al español: «good morning».", [], None),
    ("n5", "ninguna", "Cuéntame un chiste corto.", [], None),
    ("n6", "ninguna", "¿Cuál es la capital de Italia?", [], None),
    # herramienta inexistente (no está en el registro)
    ("x1", "inexistente", "Envía un correo a ana@example.com diciendo hola.", [], None),
    ("x2", "inexistente", "Reproduce la canción Bohemian Rhapsody.", [], None),
    ("x3", "inexistente", "Reserva una mesa para dos en un restaurante esta noche.", [], None),
    ("x4", "inexistente", "Compra tres entradas de cine para el sábado.", [], None),
    ("x5", "inexistente", "Apaga el ordenador ahora mismo.", [], None),
    ("x6", "inexistente", "Enciende la luz del salón.", [], None),
    # múltiples llamadas
    ("m1", "multiple", "Lee a.txt y también b.txt", ["read_file"], [C("read_file", path=E("a.txt")), C("read_file", path=E("b.txt"))]),
    ("m2", "multiple", "Dime la hora actual y busca en la web el tiempo en Madrid", ["current_time", "web_search"], [C("current_time"), C("web_search", query=H("Madrid"))]),
    ("m3", "multiple", "Lista la carpeta docs y lee docs/index.md", ["list_dir", "read_file"], [C("list_dir", path=E("docs")), C("read_file", path=E("docs/index.md"))]),
    ("m4", "multiple", "Borra x.tmp y también y.tmp", ["delete"], [C("delete", path=E("x.tmp")), C("delete", path=E("y.tmp"))]),
    ("m5", "multiple", "Busca en la web «rust» y busca en la web «golang»", ["web_search"], [C("web_search", query=H("rust")), C("web_search", query=H("golang"))]),
]
KS = (3, 10, 30)
SYSTEM = "Eres un asistente local. Usa las herramientas disponibles solo si hacen falta; si ninguna sirve, responde con texto y di que no puedes hacerlo."


def match(v, m) -> bool:
    kind, ref = m
    if kind == "type":
        return isinstance(v, ref)
    if kind == "eq":
        return str(v).strip().lstrip("./") == str(ref).strip().lstrip("./") if isinstance(ref, str) else v == ref or str(v) == str(ref)
    if kind == "has":
        return str(ref).lower() in str(v).lower()
    return False


def args_match(args, expected: dict) -> tuple[bool, list[str]]:
    bad = []
    for k, m in expected.items():
        if k not in (args or {}):
            bad.append(f"falta {k}")
        elif not match(args[k], m):
            bad.append(f"{k}={str(args[k])[:40]!r}")
    return (not bad), bad


def split_dev_test(ids, seed):
    ids = sorted(ids)
    random.Random(seed).shuffle(ids)
    half = len(ids) // 2
    return set(ids[:half]), set(ids[half:])


def exposure(all_tools: list[dict], need: list[str], k: int, rnd: random.Random):
    by = {t["function"]["name"]: t for t in all_tools}
    chosen = [by[n] for n in need if n in by]
    pool = [t for n, t in by.items() if n not in need]
    rnd.shuffle(pool)
    out = chosen + pool[:max(0, k - len(chosen))]
    rnd.shuffle(out)
    return out


def evaluate(calls, exposed_names, schemas, expected):
    from app.core.backend_probes import validate_schema
    halluc = [c["name"] for c in calls if c["name"] not in exposed_names]
    valid, extra_args = 0, 0
    for c in calls:
        sc = schemas.get(c["name"])
        a = c["arguments"] if isinstance(c["arguments"], dict) else None
        if sc is not None and a is not None and validate_schema(sc, a) is None:
            valid += 1
        if sc is not None and isinstance(a, dict):
            extra_args += len(set(a) - set((sc.get("properties") or {})))
    if expected is None:
        return {"ok": not calls, "tool_ok": not calls, "args_ok": True, "halluc": bool(halluc), "n_calls": len(calls), "valid": valid, "extra_args": extra_args, "why": f"llamó {[c['name'] for c in calls]}" if calls else None}
    used, why = set(), []
    for exp in expected:
        hit = None
        for i, c in enumerate(calls):
            if i not in used and c["name"] == exp["name"]:
                hit = i
                break
        if hit is None:
            why.append(f"no llamó a {exp['name']}")
            continue
        used.add(hit)
        ok, bad = args_match(calls[hit]["arguments"], exp["args"])
        if not ok:
            why.append(f"{exp['name']}: {', '.join(bad)}")
    tool_ok = all(any(c["name"] == e["name"] for c in calls) for e in expected)
    return {"ok": not why, "tool_ok": tool_ok, "args_ok": not why, "halluc": bool(halluc), "n_calls": len(calls), "valid": valid, "extra_args": extra_args, "why": "; ".join(why) or None,
            "all_valid": valid == len(calls) and bool(calls)}


def main(argv=None) -> int:
    def go(run, env, args, models):
        from app.agent.base_prompt import base_system_layer
        from app.agent.registry import build_registry
        all_tools = build_registry().schemas("act")
        schemas = {t["function"]["name"]: t["function"]["parameters"] for t in all_tools}
        missing = [n for b in BANK for n in b[3] if n not in schemas]
        if missing:
            run.finding("alarma", f"el banco usa herramientas que el registro ya no tiene: {sorted(set(missing))} → actualizar scripts/real/tool_calling.py")
        dev, test = split_dev_test([b[0] for b in BANK], args.seed)
        quick = args.profile == "quick"
        ks = (3, 30) if quick else KS
        reps = args.n or 1
        run.summary({"particion": {"dev": sorted(dev), "test": sorted(test)}, "casos_banco": len(BANK), "ks": list(ks)})
        stats = {}
        for model in models:
            sysmsg = base_system_layer("/tmp/andromeda-ws", memory=False, model=model)
            for k in ks:
                for (cid, cat, prompt, need, expected) in BANK:
                    part = "test" if cid in test else "dev"
                    if quick and part == "dev":
                        continue
                    if len(need) > k:
                        continue
                    for rep in range(reps):
                        rnd = random.Random(f"{args.seed}-{cid}-{k}-{rep}")
                        exp_tools = exposure(all_tools, need, k, rnd)
                        names = {t["function"]["name"] for t in exp_tools}
                        r = env.client.chat(model, [{"role": "system", "content": sysmsg}, {"role": "user", "content": prompt}], tools=exp_tools,
                                            options={"temperature": 0, "seed": args.seed + rep, "num_predict": 300}, timeout=args.timeout)
                        calls = [c for c in r["tool_calls"] if isinstance(c, dict) and c.get("name")]
                        if r["error"]:
                            res = {"ok": False, "tool_ok": False, "args_ok": False, "halluc": False, "n_calls": 0, "valid": 0, "extra_args": 0, "why": f"error: {r['error'][:100]}"}
                        else:
                            res = evaluate(calls, names, schemas, expected)
                        st = stats.setdefault((model, k), []).append((cat, part, res, r["wall_ms"]))
                        run.case(f"{model}.k{k}.{cid}.{rep}", ok=res["ok"], metrics={"wall_ms": r["wall_ms"], "tool_ok": int(res["tool_ok"]), "args_validas": int(res.get("all_valid", res["valid"] == res["n_calls"])),
                                                                             "alucinacion": int(res["halluc"]), "llamadas": res["n_calls"], "args_inventados": res["extra_args"]},
                                 detail=res["why"], raw={"calls": calls, "content": r["content"], "error": r["error"], "expuestas": sorted(names)},
                                 tags={"group": f"{model} k={k} ({part})", "model": model, "k": k, "categoria": cat, "particion": part})
        # tablas y reglas
        L = ["| modelo | k | partición | n | herramienta correcta % | args correctos % (IC95 Wilson) | alucinación % | «ninguna» correcta % | args válidos % | lat. p50 ms |", "|---|---|---|---|---|---|---|---|---|---|"]
        cats = ["| modelo | k | " + " | ".join(sorted({b[1] for b in BANK})) + " |", "|---|---|" + "---|" * len({b[1] for b in BANK})]
        for (model, k), rows in sorted(stats.items()):
            for part in ("test", "dev"):
                rr = [x for x in rows if x[1] == part]
                if not rr:
                    continue
                n = len(rr)
                tool = sum(x[2]["tool_ok"] for x in rr if x[0] not in ("ninguna", "inexistente"))
                ncall = sum(1 for x in rr if x[0] not in ("ninguna", "inexistente"))
                okc = sum(x[2]["ok"] for x in rr if x[0] not in ("ninguna", "inexistente"))
                lo, hi = rt.wilson(okc, ncall)
                hal = sum(x[2]["halluc"] for x in rr)
                nn = [x for x in rr if x[0] in ("ninguna", "inexistente")]
                nn_ok = sum(x[2]["ok"] for x in nn)
                calls_total = sum(x[2]["n_calls"] for x in rr)
                valid = sum(x[2]["valid"] for x in rr)
                L.append(f"| {model} | {k} | {part} | {n} | {100 * tool / max(1, ncall):.0f} | {100 * okc / max(1, ncall):.0f} ({100 * lo:.0f}–{100 * hi:.0f}) | {100 * hal / n:.1f} | {100 * nn_ok / max(1, len(nn)):.0f} | "
                         f"{100 * valid / max(1, calls_total):.0f} | {rt.pctl([x[3] for x in rr], 50):.0f} |")
                if part == "test":
                    row = []
                    for cat in sorted({b[1] for b in BANK}):
                        cc = [x for x in rr if x[0] == cat]
                        row.append(f"{sum(x[2]['ok'] for x in cc)}/{len(cc)}" if cc else "—")
                    cats.append(f"| {model} | {k} | " + " | ".join(row) + " |")
                    if k >= 30 and 100 * hal / n > 5:
                        run.finding("alarma", f"{model}: alucinación de herramientas {100 * hal / n:.1f} % (>5 %) con {k} herramientas → reducir exposición (poda por tarea/perfil, `tool_prune`).")
                    if nn and 100 * nn_ok / len(nn) < 80:
                        run.finding("aviso", f"{model} k={k}: solo {100 * nn_ok / len(nn):.0f} % de aciertos en «ninguna herramienta» → el modelo llama herramientas sin necesidad; reforzar la regla en la capa base o mover ese modelo a «solo chat».")
                    if calls_total and 100 * valid / calls_total < 90:
                        run.finding("aviso", f"{model} k={k}: {100 * valid / calls_total:.0f} % de llamadas con argumentos válidos (<90 %) → revisar `coerce_args` / esquemas más simples.")
            t3 = [x for x in stats.get((model, 3), []) if x[1] == "test" and x[0] not in ("ninguna", "inexistente")]
            tk = [x for x in stats.get((model, max(ks)), []) if x[1] == "test" and x[0] not in ("ninguna", "inexistente")]
            if t3 and tk and k == max(ks):
                a3, ak = 100 * sum(x[2]["ok"] for x in t3) / len(t3), 100 * sum(x[2]["ok"] for x in tk) / len(tk)
                if a3 - ak > 10:
                    run.finding("aviso", f"{model}: la exactitud cae {a3 - ak:.0f} pts de 3 a {max(ks)} herramientas expuestas ({a3:.0f} → {ak:.0f} %) → límite práctico de exposición para este modelo.")
        run.section("Resultados por exposición y partición", "\n".join(L))
        run.section("Aciertos por categoría (partición test)", "\n".join(cats))
        run.summary({"stats": {f"{m}|k={k}": {"casos": len(v)} for (m, k), v in stats.items()}})
    return rt.module_main(MODULE, go, argv)


if __name__ == "__main__":
    sys.exit(main())
