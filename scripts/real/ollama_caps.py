"""ollama_caps (R1): capacidades REALES por modelo (batería BE-02 del repo + etiquetas de un token, logprobs top-k, think, format, tools, visión)
y diferencias frente a lo que /api/show declara."""
from __future__ import annotations

import asyncio
import base64
import json
import re
import struct
import sys
import zlib

from scripts.real import rt

MODULE = {"name": "ollama_caps", "profiles": ["quick", "full"], "needs": ["ollama"], "est_minutes": {"quick": 4, "full": 20},
          "help": "Batería BE-02 real por modelo + etiquetas de un token (A-Z, 01-77), logprobs top-k, think, format json_schema, tool-calling 1/3/10, visión; tabla de capacidades y diferencias con /api/show."}

LETTERS = [chr(c) for c in range(65, 91)]
NUMS = [f"{i:02d}" for i in range(1, 78)]
NUMS_QUICK = ["01", "09", "10", "11", "19", "20", "33", "50", "64", "69", "70", "77"]


def png_color(rgb=(220, 30, 30), size=48) -> str:
    """PNG sólido en base64 (stdlib)."""
    raw = b"".join(b"\x00" + bytes(rgb) * size for _ in range(size))

    def ch(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    png = b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b"")
    return base64.b64encode(png).decode()


def validate(schema: dict, v) -> str | None:
    try:
        from app.core.backend_probes import validate_schema
        return validate_schema(schema, v)
    except Exception:                                    # noqa: BLE001
        return None


def opts(args, n=64, **kw):
    return {"temperature": 0, "seed": args.seed, "num_predict": n, **kw}


def U(t):
    return [{"role": "user", "content": t}]


def tool(name, desc, props, req):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {"type": "object", "properties": props, "required": req}}}


TOOLS10 = [tool("obtener_clima", "Obtiene el tiempo actual de una ciudad.", {"ciudad": {"type": "string"}}, ["ciudad"]),
           tool("sumar", "Suma dos enteros.", {"a": {"type": "integer"}, "b": {"type": "integer"}}, ["a", "b"]),
           tool("leer_archivo", "Lee un archivo de texto del disco.", {"ruta": {"type": "string"}}, ["ruta"]),
           tool("buscar_web", "Busca en la web.", {"consulta": {"type": "string"}}, ["consulta"]),
           tool("enviar_correo", "Envía un correo electrónico.", {"para": {"type": "string"}, "asunto": {"type": "string"}}, ["para", "asunto"]),
           tool("crear_evento", "Crea un evento de calendario.", {"titulo": {"type": "string"}, "dia": {"type": "string"}}, ["titulo"]),
           tool("traducir", "Traduce un texto.", {"texto": {"type": "string"}, "idioma": {"type": "string"}}, ["texto", "idioma"]),
           tool("convertir_moneda", "Convierte importes entre monedas.", {"importe": {"type": "number"}, "de": {"type": "string"}, "a": {"type": "string"}}, ["importe", "de", "a"]),
           tool("listar_carpeta", "Lista el contenido de una carpeta.", {"ruta": {"type": "string"}}, ["ruta"]),
           tool("temporizador", "Programa un temporizador en minutos.", {"minutos": {"type": "integer"}}, ["minutos"])]

SCHEMAS = {
    "simple": {"type": "object", "properties": {"respuesta": {"type": "string", "enum": ["si", "no"]}, "n": {"type": "integer"}}, "required": ["respuesta", "n"], "additionalProperties": False},
    "anidado": {"type": "object", "properties": {"persona": {"type": "object", "properties": {"nombre": {"type": "string"}, "edad": {"type": "integer"}}, "required": ["nombre", "edad"]},
                                                  "etiquetas": {"type": "array", "items": {"type": "string"}}}, "required": ["persona", "etiquetas"]},
    "enum_bool": {"type": "object", "properties": {"prioridad": {"type": "string", "enum": ["alta", "media", "baja"]}, "urgente": {"type": "boolean"}}, "required": ["prioridad", "urgente"]},
}


def probe_row(run, model, name, r):
    reason = r.get("reason") or ""
    if not r["available"] and "does not support" in str(reason).lower():
        # el modelo NO ofrece esa capacidad (400 de Ollama): es un dato de capacidades, no un fallo del producto
        what = "tools" if rt.no_tools_error(reason) else "esta capacidad"
        run.case(f"{model}.be02.{name}", ok=None, detail=f"OMITIDO: modelo sin {what} ({str(reason)[:120]})", raw=r, tags={"group": "be02", "model": model, "cap": name, "omitido": True})
        return
    run.case(f"{model}.be02.{name}", ok=r["available"], detail=reason or json.dumps(r.get("detail"), ensure_ascii=False)[:200], raw=r, tags={"group": "be02", "model": model, "cap": name})


def run_battery(run, env, args, model, declared_ctx):
    from app.core import backend_probes as bp
    from app.core.backend_iface import OllamaAdapter
    cap_ctx = 2048 if args.profile == "quick" else 6144
    ctx = min(cap_ctx, declared_ctx - 600) if declared_ctx and declared_ctx > 1500 else cap_ctx
    cfg = bp.ProbeConfig(labels=("A", "B"), ctx_tokens=max(512, ctx), timeout_s=min(args.timeout, 240.0))
    ad = OllamaAdapter(env.base, timeout=args.timeout)
    ent = asyncio.run(bp.run_battery(ad, model, cfg, save=False))
    caps = ent.get("caps") or {}
    res = {}
    for name in bp.PROBE_ORDER:
        r = caps.get(name)
        if r is None:
            continue
        r = {"available": bool(r.get("available")), "reason": r.get("reason"), "detail": r.get("detail"), "declared": r.get("declared")}
        res[name] = r
        probe_row(run, model, name, r)
    return res


def label_tokens(run, env, args, model):
    labels = LETTERS + (NUMS if args.profile == "full" else NUMS_QUICK)
    multi, nolp = [], 0
    for lab in labels:
        r = env.client.chat(model, U(f"Repite exactamente la etiqueta: {lab}"), options=opts(args, 1), logprobs=True, top_logprobs=5)
        lps = r["logprobs"] or []
        if r["error"]:
            run.case(f"{model}.etiqueta.{lab}", ok=False, detail=r["error"][:160], raw=r["error"], tags={"group": "etiquetas", "model": model})
            continue
        if lps:
            first = re.sub(r"^[\s▁Ġ]+|[\s▁Ġ]+$", "", str(lps[0].get("token", "")))
            single = first == lab
            method = "logprobs"
        else:
            nolp += 1
            single = r["content"].strip() == lab and (r["eval_count"] or 1) == 1
            method = "contenido+eval_count"
        if not single:
            multi.append(lab)
        run.case(f"{model}.etiqueta.{lab}", ok=single, metrics={"wall_ms": r["wall_ms"]}, detail=f"método={method}; primer token={lps[0].get('token') if lps else None!r}; contenido={r['content'][:20]!r}",
                 raw={"content": r["content"], "logprobs": lps[:3], "eval_count": r["eval_count"]}, tags={"group": f"etiquetas_{'letras' if lab.isalpha() else 'numeros'}", "model": model})
    return {"letras_multi": [x for x in multi if x.isalpha()], "numeros_multi": [x for x in multi if not x.isalpha()], "sin_logprobs": nolp}


def logprobs_topk(run, env, args, model):
    out = {}
    for k in (1, 5, 10, 20):
        r = env.client.chat(model, U("¿Cuál es la capital de Francia? Responde con una palabra."), options=opts(args, 4), logprobs=True, top_logprobs=k)
        lps = r["logprobs"] or []
        got = len(lps[0].get("top_logprobs") or lps[0].get("top") or []) if lps else 0
        mono = bool(lps) and all((a.get("logprob", 0) >= b.get("logprob", 0)) for a, b in zip(lps[0].get("top_logprobs", []), lps[0].get("top_logprobs", [])[1:], strict=False))
        ok = bool(lps) and got >= min(k, 1) and (got == k or k == 1)
        out[k] = got
        run.case(f"{model}.top_logprobs.{k}", ok=ok if not r["error"] else False, metrics={"devueltos": got}, detail=r["error"] or f"pedidos {k}, devueltos {got}, orden descendente={mono}",
                 raw={"logprobs": lps[:2], "error": r["error"]}, tags={"group": "logprobs_topk", "model": model})
    return out


def think_control(run, env, args, model):
    q = U("¿Cuánto es 17*23? Razona antes de responder.")
    res = {}
    levels = [("true", True), ("false", False)] + ([("low", "low"), ("high", "high")] if "gpt-oss" in model.lower() else [])
    for nm, v in levels:
        r = env.client.chat(model, q, options=opts(args, 400), think=v)
        th = len(r["thinking"])
        res[nm] = th
        run.case(f"{model}.think.{nm}", ok=None if not r["error"] else False, metrics={"pensamiento_chars": th, "contenido_chars": len(r["content"]), "wall_ms": r["wall_ms"], "eval_count": r["eval_count"] or 0},
                 detail=r["error"] or f"think={v!r}: pensamiento {th} car., respuesta {len(r['content'])} car.", raw={"content": r["content"], "thinking": r["thinking"], "error": r["error"]},
                 tags={"group": "think", "model": model})
    ctl = ("true" in res and res["true"] > 0 and res.get("false", 0) == 0)
    run.case(f"{model}.think.controlable", ok=ctl, detail=f"con think=true {res.get('true')} car.; con think=false {res.get('false')} car.", tags={"group": "think", "model": model})
    return ctl


def format_schema(run, env, args, model):
    n = args.n or (2 if args.profile == "quick" else 5)
    res = {}
    for nm, sc in SCHEMAS.items():
        okc = 0
        for i in range(n):
            r = env.client.chat(model, U("Genera un objeto de ejemplo coherente para este esquema: " + json.dumps(sc, ensure_ascii=False) + (f"\nDATOS_JSON: {json.dumps(_example(sc), ensure_ascii=False)}" if args.fake else "")), format=sc, options=opts(args, 200, seed=args.seed + i))
            err = r["error"]
            v = None
            if not err:
                try:
                    v = json.loads(r["content"])
                    err = validate(sc, v)
                except ValueError:
                    err = "no es JSON"
            okc += err is None
            run.case(f"{model}.format.{nm}.{i}", ok=err is None, metrics={"wall_ms": r["wall_ms"]}, detail=err, raw=r["content"] or r["error"], tags={"group": f"format_{nm}", "model": model})
        res[nm] = f"{okc}/{n}"
    return res


def _example(sc):
    if sc.get("type") == "object":
        return {k: _example(v) for k, v in (sc.get("properties") or {}).items()}
    if "enum" in sc:
        return sc["enum"][0]
    return {"string": "x", "integer": 1, "boolean": True, "array": ["a"]}.get(sc.get("type"), "x")


def tool_calling(run, env, args, model):
    ok_t, why = rt.supports_tools(env.client, model)
    if not ok_t:
        run.case(f"{model}.tools", ok=None, detail=f"OMITIDO: modelo sin tools ({why}); no cuenta como fallo", tags={"group": "tools", "model": model, "omitido": True})
        return {}
    n = args.n or (2 if args.profile == "quick" else 5)
    res = {}
    for k in (1, 3, 10):
        tools = TOOLS10[:k]
        okc = 0
        for i in range(n):
            r = env.client.chat(model, U('Dime el tiempo actual en "Madrid" usando la herramienta obtener_clima.'), tools=tools, options=opts(args, 200, seed=args.seed + i))
            calls = r["tool_calls"]
            good = bool(calls) and calls[0]["name"] == "obtener_clima" and isinstance(calls[0]["arguments"], dict) and "madrid" in json.dumps(calls[0]["arguments"], ensure_ascii=False).lower()
            okc += good
            run.case(f"{model}.tools{k}.{i}", ok=good, metrics={"wall_ms": r["wall_ms"]}, detail=r["error"] or (f"llamó {[c['name'] for c in calls]}" if calls else "sin llamada"),
                     raw={"calls": calls, "content": r["content"], "error": r["error"]}, tags={"group": f"tools_{k}", "model": model})
        res[k] = f"{okc}/{n}"
    return res


def vision(run, env, args, model, declared):
    if "vision" not in declared and args.profile != "full":
        run.case(f"{model}.vision", ok=None, detail="no declara visión; omitida en quick", tags={"group": "vision", "model": model})
        return None
    msg = [{"role": "user", "content": "¿De qué color es esta imagen? Responde con una palabra.", "images": [png_color()]}]
    r = env.client.chat(model, msg, options=opts(args, 256))
    txt = ((r["content"] or "") + " " + (r.get("thinking") or "")).lower().strip()
    works = not r["error"] and bool(re.search(r"rojo|red|roja|rouge|vermell", txt))
    if not r["error"] and not txt:                                          # sin texto alguno: inconcluso, no «no tiene visión»
        run.case(f"{model}.vision", ok=None, detail="OMITIDO: respuesta vacía (¿gasta el presupuesto pensando?); no se puede afirmar que no vea", raw={"content": r["content"], "error": r["error"]}, tags={"group": "vision", "model": model})
        return None
    run.case(f"{model}.vision", ok=(works if "vision" in declared else None), metrics={"wall_ms": r["wall_ms"]}, detail=r["error"] or f"respuesta {txt[:40]!r}", raw={"content": r["content"], "error": r["error"]}, tags={"group": "vision", "model": model})
    return works


def main(argv=None) -> int:
    def go(run, env, args, models):
        rows = []
        for model in models:
            try:
                sh = env.client.show(model)
            except rt.OllamaError as e:
                sh = {}
                run.case(f"{model}.show", ok=False, detail=str(e)[:200], tags={"group": "show", "model": model})
            declared = {str(c).lower() for c in (sh.get("capabilities") or [])}
            dctx = next((int(v) for k, v in (sh.get("model_info") or {}).items() if str(k).endswith(".context_length") and isinstance(v, (int, float))), None)
            row = {"modelo": model, "declara": sorted(declared), "ventana": dctx}
            try:
                be = run_battery(run, env, args, model, dctx)
            except Exception as e:                       # noqa: BLE001
                be = {}
                run.case(f"{model}.be02", ok=False, detail=f"la batería no pudo ejecutarse: {type(e).__name__}: {str(e)[:150]}", tags={"group": "be02", "model": model})
            row["be02"] = {k: v["available"] for k, v in be.items()}
            row["etiquetas"] = label_tokens(run, env, args, model)
            row["topk"] = logprobs_topk(run, env, args, model)
            row["think"] = think_control(run, env, args, model)
            row["format"] = format_schema(run, env, args, model)
            row["tools"] = tool_calling(run, env, args, model)
            row["vision"] = vision(run, env, args, model, declared)
            # declarado vs medido
            pairs = [("tools", "tools", be.get("tools", {}).get("available")), ("thinking", "reasoning_control", be.get("reasoning_control", {}).get("available")),
                     ("vision", "vision", row["vision"])]
            diffs = []
            for dcap, _n, real in pairs:
                if real is None:
                    continue
                ok = (dcap in declared) == bool(real)
                if not ok:
                    diffs.append(f"{dcap}: declara={'sí' if dcap in declared else 'no'} / real={'sí' if real else 'no'}")
                run.case(f"{model}.declarado_vs_real.{dcap}", ok=ok, detail=f"declara={dcap in declared}, real={bool(real)}", tags={"group": "declarado_vs_real", "model": model})
            row["diferencias"] = diffs
            rows.append(row)
            if diffs:
                run.finding("alarma", f"{model}: /api/show no coincide con lo medido ({'; '.join(diffs)}) → Andromeda no debe fiarse de lo declarado; usar las sondas (backend_caps.reconcile).")
            e = row["etiquetas"]
            if e["letras_multi"] or e["numeros_multi"]:
                run.finding("aviso", f"{model}: etiquetas que NO son un token: letras {e['letras_multi'] or '—'}, números {e['numeros_multi'] or '—'} → el clasificador por logprobs de un token no es fiable con ellas; usar solo etiquetas de un token (p. ej. A–Z) para este tokenizador.")
            if e["sin_logprobs"]:
                run.finding("alarma", f"{model}: logprobs vacíos en {e['sin_logprobs']} peticiones → versión de Ollama sin soporte o campo ignorado.")
            if not row["think"] and "thinking" in declared:
                run.finding("aviso", f"{model}: declara thinking pero `think=false` no lo apaga o `think=true` no devuelve pensamiento → no confiar en el control de razonamiento.")
            if any(v.split("/")[0] != v.split("/")[1] for v in row["format"].values()):
                run.finding("aviso", f"{model}: `format` json_schema falla algún esquema ({row['format']}) → usar prompt+reparación como respaldo.")
            t = row["tools"]
            if t.get(10, "0/1").split("/")[0] < t.get(1, "0/1").split("/")[0]:
                run.finding("aviso", f"{model}: la exactitud de herramientas cae con 10 herramientas ({t}) → reducir exposición.")
        hdr = "| modelo | declara | ventana | BE-02 disponibles | think | format | tools 1/3/10 | visión | dif. con /api/show |\n|---|---|---|---|---|---|---|---|---|\n"
        body = "\n".join(f"| {r['modelo']} | {','.join(r['declara']) or '—'} | {r['ventana'] or '—'} | {sum(r['be02'].values())}/{len(r['be02'])} (fallan: {', '.join(k for k, v in r['be02'].items() if not v) or 'ninguna'}) | "
                         f"{'sí' if r['think'] else 'no'} | {r['format']} | {r['tools']} | {r['vision']} | {'; '.join(r['diferencias']) or '—'} |" for r in rows)
        run.section("Tabla de capacidades (medido)", hdr + body)
        run.summary({"capacidades": rows})
    return rt.module_main(MODULE, go, argv)


if __name__ == "__main__":
    sys.exit(main())
