"""eval/andromeda_suites/artefactos.py — Artefactos: crear documento, presentación y hoja con estructura VERIFICABLE.

El modelo recibe la herramienta real `create_document` (descripción y esquema de `app.agent.docgen`). Su guion pasa por el
camino de producción: `docspec.schema.validate` → `docspec.render.render` → `docspec.verify.verify` (reabre el archivo). Como en
producción, si el guion es inválido el modelo recibe el error y tiene UN reintento. Después se comprueba la estructura pedida
(encabezados, tabla, títulos de diapositivas, hoja/columnas/filas/fórmula). Un caso cuenta si todo pasa.
"""
from __future__ import annotations

import json
import time

from eval.andromeda_suites.comun import cargar_datos, herramienta, inf, llamadas, llamar, resultado
from eval.std.registry import Benchmark, registrar
from eval.std.stats import resumen_binario


def _tool() -> dict:
    from app.agent.docgen import DESCRIPTION
    return herramienta("create_document", DESCRIPTION, {"path": {"type": "string", "description": "Ruta del archivo (extensión = formato)"},
                                                        "spec": {"type": "object", "description": "Guion declarativo versión 1"}},
                       ["path", "spec"])


def procesar(spec_in) -> tuple[dict | None, list[str]]:
    """→ (guion normalizado, problemas). Camino real de producción."""
    from app.docspec.render import render
    from app.docspec.schema import SpecError, validate
    from app.docspec.verify import verify
    if isinstance(spec_in, str):
        try:
            spec_in = json.loads(spec_in)
        except ValueError:
            return None, ["el guion no es JSON válido"]
    try:
        spec = validate(spec_in)
    except SpecError as e:
        return None, e.problems
    try:
        data = render(spec)
    except Exception as e:                            # noqa: BLE001
        return None, [f"no se pudo generar: {type(e).__name__}: {str(e)[:300]}"]   # LOTE-R5-EVAL: el texto, como producción
    rep = verify(data, spec)
    return (spec, []) if rep.ok else (None, rep.fallos)


def estructura_ok(spec: dict, e: dict) -> bool:
    if spec.get("format") != e["formato"]:
        return False
    norm = lambda s: str(s or "").strip().strip("«»\"'").lower()  # noqa: E731
    if e["formato"] in ("docx", "pdf", "md", "html"):
        bl = spec.get("blocks") or []
        enc = any(b.get("type") == "heading" and e["encabezado"].lower() in norm(b.get("text")) for b in bl)
        tab = any(b.get("type") == "table" and [norm(h) for h in (b.get("header") or [])][:len(e["tabla_cabecera"])]
                  == [h.lower() for h in e["tabla_cabecera"]] and len(b.get("rows") or []) >= e["min_filas"] for b in bl)
        return enc and tab
    if e["formato"] == "pptx":
        sl = spec.get("slides") or []
        return ([norm(s.get("title")) for s in sl] == [t.lower() for t in e["titulos"]]
                and all(len(s.get("bullets") or []) >= e["min_vinetas"] for s in sl))
    if e["formato"] == "xlsx":
        sh = next((s for s in spec.get("sheets") or [] if norm(s.get("name")) == e["hoja"].lower()), None)
        if sh is None:
            return False
        cols = [norm(c.get("name")) for c in sh.get("columns") or []]
        f = e["formula"]
        form = any(str(x.get("cell", "")).upper() == f["celda"] and f["contiene"] in str(x.get("formula", "")).upper().replace(" ", "")
                   for x in sh.get("formulas") or [])
        return cols[:len(e["columnas"])] == [c.lower() for c in e["columnas"]] and len(sh.get("rows") or []) == e["filas"] and form
    return False


async def run_artefactos(b, ctx) -> dict:
    t0 = time.monotonic()
    tool = _tool()
    filas, infs = [], []
    for c in cargar_datos("artefactos_casos.json"):
        msgs = [{"role": "system", "content": "Cuando pidan un archivo, créalo con create_document."},
                {"role": "user", "content": c["consulta"]}]
        spec, problemas, intentos, llamo = None, [], 0, False
        for intento in range(2):
            intentos = intento + 1
            rep, dt = await llamar(ctx, msgs, {"tools": [tool]})
            infs.append(inf(rep, dt))
            call = next((x for x in llamadas(rep, {"create_document"}) if x["name"] == "create_document"), None)
            if call is None:
                problemas = ["no llamó a create_document"]
                break
            llamo = True
            spec, problemas = procesar((call.get("arguments") or {}).get("spec"))
            if spec is not None:
                break
            msgs += [{"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "create_document", "arguments": call.get("arguments")}}]},
                     {"role": "tool", "content": "El guion no es válido:\n- " + "\n- ".join(problemas[:10]) + "\nCorrige el guion y vuelve a llamar a create_document."}]
        est = spec is not None and estructura_ok(spec, c["espera"])
        filas.append({"id": c["id"], "ok": est, "llamo": llamo, "valido": spec is not None, "intentos": intentos,
                      "motivo": "" if est else ("; ".join(problemas[:2]) if problemas else "estructura distinta de la pedida")})
    sub = {"llama_herramienta": resumen_binario(f["llamo"] for f in filas), "guion_valido": resumen_binario(f["valido"] for f in filas),
           "a_la_primera": resumen_binario(f["valido"] and f["intentos"] == 1 for f in filas)}
    return resultado(b, ctx, filas, infs, t0, sub=sub,
                     avisos=["Estructura verificada por código; la calidad del texto y el diseño visual no se puntúan."])


registrar(Benchmark("artefactos", "Artefactos: documento, presentación y hoja", "andromeda", "artefactos", "casos con estructura correcta",
                    "create_document real + docspec validate/render/verify", {"rapido": 3, "estandar": 3, "completo": 3}, 30,
                    en_rapido=True, ejecutar=run_artefactos))
