"""structured_out (R1): salida estructurada con 15 esquemas (anidados, enums, opcionales, arrays largos, unicode) y 3 estrategias:
`format` (Ollama json_schema), `prompt_repair` (prompt + una reparación) y `retry` (hasta 3 intentos). Métricas: validez, fidelidad semántica
(campo a campo contra la verdad), latencia, intentos y fallos por modelo."""
from __future__ import annotations

import json
import re
import sys

from scripts.real import rt

MODULE = {"name": "structured_out", "profiles": ["quick", "full"], "needs": ["ollama"], "est_minutes": {"quick": 5, "full": 25},
          "help": "15 esquemas x 3 estrategias (format, prompt+reparación, reintento): validez, fidelidad semántica, latencia, fallos por modelo."}

STRATEGIES = ("format", "prompt_repair", "retry")


# ── validador JSON Schema (subconjunto amplio, stdlib) ──────────────────────────────────────────────────────────────────────
def validate(sc: dict, v, path="$") -> str | None:
    if "anyOf" in sc:
        errs = [validate(s, v, path) for s in sc["anyOf"]]
        return None if any(e is None for e in errs) else f"{path}: ninguna alternativa de anyOf"
    t = sc.get("type")
    if isinstance(t, list):
        if not any(validate({**sc, "type": x}, v, path) is None for x in t):
            return f"{path}: tipo no permitido"
        return None
    tm = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}
    if t == "integer":
        if not isinstance(v, int) or isinstance(v, bool):
            return f"{path}: se esperaba integer"
    elif t == "number":
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            return f"{path}: se esperaba number"
    elif t in tm and not isinstance(v, tm[t]):
        return f"{path}: se esperaba {t}"
    if "enum" in sc and v not in sc["enum"]:
        return f"{path}: valor fuera de enum ({str(v)[:30]})"
    if isinstance(v, str):
        if "minLength" in sc and len(v) < sc["minLength"]:
            return f"{path}: demasiado corto"
        if "pattern" in sc and not re.search(sc["pattern"], v):
            return f"{path}: no cumple el patrón"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if "minimum" in sc and v < sc["minimum"]:
            return f"{path}: < mínimo"
        if "maximum" in sc and v > sc["maximum"]:
            return f"{path}: > máximo"
    if isinstance(v, list):
        if "minItems" in sc and len(v) < sc["minItems"]:
            return f"{path}: menos de {sc['minItems']} elementos ({len(v)})"
        if "maxItems" in sc and len(v) > sc["maxItems"]:
            return f"{path}: más de {sc['maxItems']} elementos ({len(v)})"
        for i, x in enumerate(v):
            if "items" in sc and (e := validate(sc["items"], x, f"{path}[{i}]")):
                return e
    if isinstance(v, dict):
        props = sc.get("properties") or {}
        for k in sc.get("required") or []:
            if k not in v:
                return f"{path}: falta «{k}»"
        if sc.get("additionalProperties") is False and set(v) - set(props):
            return f"{path}: propiedades extra {sorted(set(v) - set(props))}"
        for k, sub in props.items():
            if k in v and (e := validate(sub, v[k], f"{path}.{k}")):
                return e
    return None


def leaves(x, p=""):
    if isinstance(x, dict):
        for k, v in x.items():
            yield from leaves(v, f"{p}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from leaves(v, f"{p}[{i}]")
    else:
        yield p, x


def norm(v):
    return re.sub(r"\s+", " ", v.strip().casefold()) if isinstance(v, str) else (float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v)


def fidelity(expected, got) -> float:
    exp = dict(leaves(expected))
    gl = dict(leaves(got)) if got is not None else {}
    return sum(1 for k, v in exp.items() if k in gl and norm(gl[k]) == norm(v)) / len(exp) if exp else 1.0


def parse_loose(txt: str):
    """JSON estricto; si falla, quita vallas ```json y toma el primer objeto/array equilibrado."""
    t = (txt or "").strip()
    try:
        return json.loads(t), False
    except ValueError:
        pass
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t.strip())
    try:
        return json.loads(t), True
    except ValueError:
        pass
    i = min([x for x in (t.find("{"), t.find("[")) if x >= 0], default=-1)
    if i >= 0:
        depth, ins, esc = 0, False, False
        for j in range(i, len(t)):
            c = t[j]
            if ins:
                esc = (c == "\\" and not esc)
                if c == '"' and not esc:
                    ins = False
                continue
            if c == '"':
                ins = True
            elif c in "{[":
                depth += 1
            elif c in "}]":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(t[i:j + 1]), True
                    except ValueError:
                        break
    return None, True


def S(props, req=None, extra=None):
    return {"type": "object", "properties": props, "required": req if req is not None else list(props), **({"additionalProperties": False} if extra is None else {})}


STR, INT, NUM, BOOL = {"type": "string"}, {"type": "integer"}, {"type": "number"}, {"type": "boolean"}

CASES = [
    ("persona", S({"nombre": STR, "edad": INT, "ciudad": STR}),
     "María López tiene 34 años y vive en Valencia.", {"nombre": "María López", "edad": 34, "ciudad": "Valencia"}),
    ("contacto_enum", S({"nombre": STR, "tipo": {"type": "string", "enum": ["personal", "trabajo"]}, "telefono": {"type": "string", "pattern": r"^\+?\d{9,12}$"}}),
     "Contacto de trabajo: Jordi Puig, teléfono +34611222333.", {"nombre": "Jordi Puig", "tipo": "trabajo", "telefono": "+34611222333"}),
    ("factura_anidada", S({"cliente": S({"nombre": STR, "nif": STR}), "lineas": {"type": "array", "items": S({"concepto": STR, "cantidad": INT, "precio": NUM})}, "total": NUM}),
     "Factura para Talleres Ruiz (NIF B12345678): 2 filtros de aceite a 12,50 y 1 cambio de pastillas a 80. Total 105.",
     {"cliente": {"nombre": "Talleres Ruiz", "nif": "B12345678"}, "lineas": [{"concepto": "filtro de aceite", "cantidad": 2, "precio": 12.5}, {"concepto": "cambio de pastillas", "cantidad": 1, "precio": 80}], "total": 105}),
    ("evento_opcional", S({"titulo": STR, "fecha": {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}, "lugar": {"type": ["string", "null"]}, "asistentes": {"type": "array", "items": STR}}, ["titulo", "fecha"]),
     "Cena de equipo el 2026-12-18 con Ana, Luis y Marta. No se ha decidido el lugar.", {"titulo": "Cena de equipo", "fecha": "2026-12-18", "asistentes": ["Ana", "Luis", "Marta"]}),
    ("sentimiento", S({"sentimiento": {"type": "string", "enum": ["positivo", "neutro", "negativo"]}, "confianza": {"type": "number", "minimum": 0, "maximum": 1}}, ["sentimiento"]),
     "Reseña: «El pedido llegó tarde y la caja estaba rota. Muy decepcionado.»", {"sentimiento": "negativo"}),
    ("tareas_largo", S({"tareas": {"type": "array", "minItems": 12, "items": S({"id": INT, "texto": STR})}}),
     "Lista de tareas numeradas del 1 al 12: 1 comprar pan, 2 llamar a Pau, 3 pagar luz, 4 sacar basura, 5 regar plantas, 6 limpiar cocina, 7 enviar informe, 8 reservar hotel, 9 cambiar bombilla, 10 devolver libro, 11 ir al banco, 12 hacer ejercicio.",
     {"tareas": [{"id": i + 1, "texto": t} for i, t in enumerate(["comprar pan", "llamar a Pau", "pagar luz", "sacar basura", "regar plantas", "limpiar cocina", "enviar informe", "reservar hotel", "cambiar bombilla", "devolver libro", "ir al banco", "hacer ejercicio"])]}),
    ("anidado_3", S({"empresa": S({"nombre": STR, "depto": S({"nombre": STR, "equipo": S({"nombre": STR, "miembros": {"type": "array", "items": STR}})})})}),
     "En Aritex, el departamento de Sistemas tiene el equipo Soporte formado por Pau, Nuria y Hugo.",
     {"empresa": {"nombre": "Aritex", "depto": {"nombre": "Sistemas", "equipo": {"nombre": "Soporte", "miembros": ["Pau", "Nuria", "Hugo"]}}}}),
    ("nulos_bool", S({"aprobado": BOOL, "motivo": {"type": ["string", "null"]}}),
     "La solicitud fue aprobada sin comentarios.", {"aprobado": True, "motivo": None}),
    ("receta", S({"plato": STR, "ingredientes": {"type": "array", "items": S({"nombre": STR, "cantidad": STR})}, "pasos": {"type": "array", "items": STR}}),
     "Tortilla: 4 huevos, 2 patatas, 1 cebolla. Pelar y cortar las patatas; freírlas con la cebolla; mezclar con el huevo batido y cuajar.",
     {"plato": "Tortilla", "ingredientes": [{"nombre": "huevos", "cantidad": "4"}, {"nombre": "patatas", "cantidad": "2"}, {"nombre": "cebolla", "cantidad": "1"}]}),
    ("multietiqueta", S({"etiquetas": {"type": "array", "items": {"type": "string", "enum": ["finanzas", "salud", "viajes", "tecnologia", "deporte"]}}}),
     "Artículo sobre una app de móvil para pagar el billete de tren y llevar las cuentas del viaje.", {"etiquetas": ["tecnologia", "viajes", "finanzas"]}),
    ("direccion", S({"calle": STR, "numero": INT, "cp": {"type": "string", "pattern": r"^\d{5}$"}, "pais": {"type": "string", "enum": ["ES", "FR", "DE", "CH"]}}),
     "Envíalo a Carrer de Mallorca 123, 08036 Barcelona, España.", {"calle": "Carrer de Mallorca", "numero": 123, "cp": "08036", "pais": "ES"}),
    ("resumen_3", S({"titulo": STR, "puntos": {"type": "array", "minItems": 3, "maxItems": 3, "items": STR}}),
     "Reunión: se aprueba el presupuesto, se aplaza la contratación a enero y se acuerda revisar proveedores. Titulada «Reunión de dirección».",
     {"titulo": "Reunión de dirección"}),
    ("ventas_12", S({"ventas": {"type": "array", "minItems": 12, "maxItems": 12, "items": S({"mes": {"type": "string", "enum": ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]}, "importe": INT})}}),
     "Ventas 2026 por mes: ene 100, feb 110, mar 120, abr 130, may 140, jun 150, jul 160, ago 90, sep 170, oct 180, nov 190, dic 250.",
     {"ventas": [{"mes": m, "importe": v} for m, v in zip(["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"], [100, 110, 120, 130, 140, 150, 160, 90, 170, 180, 190, 250], strict=False)]}),
    ("unicode", S({"nombre": STR, "ciudad": STR, "nota": STR}),
     "Nombre: Zoë Núñez-Çelik. Ciudad: Zürich. Nota: «¡Qué día más bonito! ☀️».", {"nombre": "Zoë Núñez-Çelik", "ciudad": "Zürich", "nota": "¡Qué día más bonito! ☀️"}),
    ("opcionales_mix", S({"id": INT, "titulo": STR, "etiqueta": STR, "prioridad": {"type": "string", "enum": ["alta", "media", "baja"]}}, ["id", "titulo"]),
     "Ticket 4821: «Error al exportar PDF». Prioridad alta.", {"id": 4821, "titulo": "Error al exportar PDF", "prioridad": "alta"}),
]


def prompt_for(sc, text, strategy, fake, expected):
    base = f"Extrae la información del texto y devuelve SOLO un objeto JSON.\nTexto: {text}"
    if strategy != "format":
        base += f"\nEl JSON debe cumplir este esquema JSON:\n{json.dumps(sc, ensure_ascii=False)}\nNo escribas nada fuera del JSON."
    if fake:                                              # solo el servidor falso: la verdad completada con relleno válido (a un modelo real NUNCA se le da)
        from scripts.real.rt_fake import _gen

        def fill(sc_, exp_):
            g = _gen(sc_)
            if isinstance(exp_, dict) and isinstance(g, dict):
                return {**g, **{k: fill((sc_.get("properties") or {}).get(k, {}), v) for k, v in exp_.items()}}
            return exp_
        base += f"\nDATOS_JSON: {json.dumps(fill(sc, expected), ensure_ascii=False)}"
    return base


def attempt(env, model, sc, msgs, strategy, args, temp, seed):
    return env.client.chat(model, msgs, format=sc if strategy == "format" else None, options={"temperature": temp, "seed": seed, "num_predict": 900}, timeout=args.timeout)


def solve(env, model, sc, text, expected, strategy, args, rep):
    temp = 0 if rep == 0 else 0.3
    msgs = [{"role": "user", "content": prompt_for(sc, text, strategy, args.fake, expected)}]
    raws, wall, calls, repaired, parsed, err = [], 0.0, 0, False, None, None
    tries = 3 if strategy == "retry" else 1
    for a in range(tries):
        r = attempt(env, model, sc, msgs, strategy, args, temp if a == 0 else max(temp, 0.5), args.seed + rep * 10 + a)
        calls += 1
        wall += r["wall_ms"] or 0
        raws.append(r["content"] or r["error"])
        parsed, _loose = parse_loose(r["content"]) if not r["error"] else (None, False)
        err = r["error"] or (None if parsed is not None else "no es JSON") or None
        if parsed is not None:
            err = validate(sc, parsed)
        if err is None:
            break
    if strategy == "prompt_repair" and err is not None:
        rep_msgs = msgs + [{"role": "assistant", "content": raws[-1] or ""}, {"role": "user", "content": f"Tu JSON no es válido ({err}). Devuelve SOLO el JSON corregido que cumpla el esquema."}]
        r = attempt(env, model, sc, rep_msgs, "prompt_repair", args, 0, args.seed)
        calls += 1
        wall += r["wall_ms"] or 0
        raws.append(r["content"] or r["error"])
        parsed, _ = parse_loose(r["content"]) if not r["error"] else (None, False)
        err = r["error"] or (None if parsed is not None else "no es JSON")
        if parsed is not None:
            err = validate(sc, parsed)
        repaired = err is None
    return parsed, err, wall, calls, repaired, raws


def main(argv=None) -> int:
    def go(run, env, args, models):
        reps = args.n or (1 if args.profile == "quick" else 3)
        agg: dict = {}
        for model in models:
            for strategy in STRATEGIES:
                for cid, sc, text, expected in CASES:
                    for rep in range(reps):
                        got, err, wall, calls, repaired, raws = solve(env, model, sc, text, expected, strategy, args, rep)
                        valid = err is None
                        fid = fidelity(expected, got) if valid else 0.0
                        agg.setdefault((model, strategy), []).append((cid, valid, fid, wall, calls, repaired))
                        run.case(f"{model}.{strategy}.{cid}.{rep}", ok=valid and fid >= 0.8, metrics={"valido": int(valid), "fidelidad": fid, "latencia_ms": wall, "llamadas": calls, "reparado": int(repaired), "exacto": int(valid and fid == 1.0)},
                                 detail=err or (f"fidelidad {fid:.2f}" if fid < 0.8 else None), raw={"salidas": raws, "esperado": expected, "parseado": got},
                                 tags={"group": f"{model} · {strategy}", "model": model, "estrategia": strategy, "esquema": cid})
        L = ["| modelo | estrategia | casos | válidos % (IC95 Wilson) | fidelidad media | exactos % | latencia p50 ms | llamadas/caso | reparados |", "|---|---|---|---|---|---|---|---|---|"]
        res = {}
        for (model, st), rows in agg.items():
            n = len(rows)
            v = sum(x[1] for x in rows)
            lo, hi = rt.wilson(v, n)
            fid = rt.mean([x[2] for x in rows])
            ex = sum(1 for x in rows if x[1] and x[2] == 1.0)
            res[(model, st)] = {"valid": v / n, "fid": fid, "n": n, "calls": rt.mean([x[4] for x in rows])}
            L.append(f"| {model} | {st} | {n} | {100 * v / n:.0f} ({100 * lo:.0f}–{100 * hi:.0f}) | {fid:.2f} | {100 * ex / n:.0f} | {rt.pctl([x[3] for x in rows], 50):.0f} | {rt.mean([x[4] for x in rows]):.2f} | {sum(x[5] for x in rows)} |")
        run.section("Resultados por modelo y estrategia", "\n".join(L))
        for model in models:
            f, p, r = res.get((model, "format")), res.get((model, "prompt_repair")), res.get((model, "retry"))
            if f and f["valid"] < 0.95:
                bad = sorted({x[0] for x in agg[(model, "format")] if not x[1]})
                run.finding("alarma", f"{model}: `format` solo da {100 * f['valid']:.0f} % de JSON válido (<95 %; esquemas que fallan: {bad}) → no confiar en `format` para este modelo; usar prompt+reparación o reintento.")
            if f and p and p["valid"] < f["valid"] - 0.10:
                run.finding("aviso", f"{model}: prompt+reparación ({100 * p['valid']:.0f} %) es >10 pts peor que `format` ({100 * f['valid']:.0f} %) → mantener `format` como estrategia principal.")
            for nm, d in (("format", f), ("prompt_repair", p), ("retry", r)):
                if d and d["valid"] > 0.9 and d["fid"] < 0.85:
                    run.finding("aviso", f"{model}/{nm}: JSON válido pero fidelidad {d['fid']:.2f} (<0.85) → el modelo rellena campos con datos equivocados; esquemas más pequeños o extracción en dos pasos.")
            if r and r["calls"] > 1.5:
                run.finding("aviso", f"{model}: el reintento necesita {r['calls']:.2f} intentos de media → coste de latencia alto; preferir `format`.")
            if f:
                peor = sorted(((cid, sum(1 for x in agg[(model, 'format')] if x[0] == cid and not x[1])) for cid, *_ in CASES), key=lambda t: -t[1])[:3]
                if peor and peor[0][1]:
                    run.finding("info", f"{model}: esquemas más difíciles con `format`: {', '.join(f'{c} ({n} fallos)' for c, n in peor if n)}.")
    return rt.module_main(MODULE, go, argv)


if __name__ == "__main__":
    sys.exit(main())
