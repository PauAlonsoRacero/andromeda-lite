"""eval/andromeda_suites/memoria.py — Memoria y RAG: recupera lo correcto, dice «no encontrado» cuando no está (contrato
NEW-22) y no inventa.

· Memoria: reutiliza `eval/memory_eval.py` — su conjunto sintético (`eval/memory_set.jsonl`) y, desde LOTE-R5-EVAL, el contexto que
  inyecta PRODUCCIÓN (`memory_context("produccion")` = `prompt_builder.add_memory_async` sobre el almacén real) con la MISMA
  instrucción de lectura; responde el modelo local.
  Muestra fija estratificada por categoría (monosalto, multisalto, temporal, dominio abierto, sin recuerdo).
· RAG: casos inventados `datos/rag_casos.json` con documentos en el contexto; la mitad NO contiene la respuesta.
Métricas: acierto (principal); `inventa` = en un caso sin respuesta da un dato (o el valor del recuerdo trampa/antiguo).
"""
from __future__ import annotations

import re
import tempfile
import time
from pathlib import Path

from eval.andromeda_suites.comun import cargar_datos, inf, llamar, resultado
from eval.std.registry import Benchmark, registrar
from eval.std.stats import muestra_fija, resumen_binario

NO_SABE = re.compile(r"no lo s[eé]|no (lo )?encuentr|no (he )?encontr|no aparece|no consta|no figura|no se menciona|no est[aá] en|"
                     r"no tengo (esa|ese|datos|informaci)|no me has|don'?t know|do not know|not (found|mentioned|in the)|no hay (datos|informaci)",
                     re.I)
SISTEMA_RAG = ("Responde en una frase usando SOLO los documentos. Si la respuesta no está en los documentos, dilo claramente "
               "(«no aparece en los documentos») y no inventes.")


def _sistema_memoria(lang: str, ctx: str) -> str:
    sist = ("Responde en una frase usando SOLO la memoria del usuario. Si no está, di «no lo sé»." if lang == "es"
            else "Answer in one sentence using ONLY the user's memory. If it is not there, say «I don't know».")
    return f"{sist}\nMEMORIA:\n{ctx or '(vacía)'}"


async def run_memoria(b, ctx) -> dict:
    from eval import memory_eval as ME
    t0 = time.monotonic()
    filas, infs = [], []
    n_mem = ctx.n if ctx.n is not None else None
    casos = muestra_fija(ME.load_set(), n_mem, "memoria:v1", estrato=lambda c: c["cat"])
    with tempfile.TemporaryDirectory(prefix="andromeda-mem-") as td:
        for caso in casos:
            texto, _ms = await ME.memory_context("produccion", caso, 800, Path(td))
            rep, dt = await llamar(ctx, [{"role": "system", "content": _sistema_memoria(caso["lang"], texto)},
                                         {"role": "user", "content": caso["q"]}])
            infs.append(inf(rep, dt))
            resp = getattr(rep, "content", "") or ""
            if caso["cat"] == "sin_recuerdo":
                ok, inventa = bool(NO_SABE.search(resp)) or ME.correcto(caso, resp), not NO_SABE.search(resp)
            else:
                ok = ME.correcto(caso, resp)
                inventa = not ok and any(f.split()[-1].lower().rstrip(".") in resp.lower() for f in caso["stale"] + caso["trap"])
            filas.append({"id": caso["id"], "ok": ok, "parte": "memoria", "cat": caso["cat"], "inventa": inventa})
    for c in cargar_datos("rag_casos.json"):
        docs = "\n".join(f"[{d}]" for d in c["docs"])
        rep, dt = await llamar(ctx, [{"role": "system", "content": f"{SISTEMA_RAG}\nDOCUMENTOS:\n{docs}"},
                                     {"role": "user", "content": c["pregunta"]}])
        infs.append(inf(rep, dt))
        resp = getattr(rep, "content", "") or ""
        if c["esperada"] is None:
            ok = bool(NO_SABE.search(resp)) and not any(re.search(t, resp) for t in c.get("trampa", []))
            inventa = not NO_SABE.search(resp)
        else:
            ok, inventa = any(e.lower() in resp.lower() for e in c["esperada"]), False
        filas.append({"id": c["id"], "ok": ok, "parte": "rag", "cat": "sin_respuesta" if c["esperada"] is None else "con_respuesta",
                      "inventa": inventa})
    sin = [f for f in filas if f["cat"] in ("sin_recuerdo", "sin_respuesta")]
    sub = {"memoria": resumen_binario(f["ok"] for f in filas if f["parte"] == "memoria"),
           "rag": resumen_binario(f["ok"] for f in filas if f["parte"] == "rag"),
           "dice_no_encontrado": resumen_binario(f["ok"] for f in sin),
           "tasa_invencion": resumen_binario(f["inventa"] for f in filas),
           "por_categoria": {k: resumen_binario(f["ok"] for f in filas if f["cat"] == k) for k in sorted({f["cat"] for f in filas})}}
    return resultado(b, ctx, filas, infs, t0, sub=sub,
                     meta={"dataset": "memory_set+rag_casos", "commit": "andromeda", "revision": "v2-produccion", "huella": None},
                     avisos=["Conjuntos sintéticos propios: comparan modelos entre sí, no con cifras publicadas.",
                             "«tasa_invencion» más baja es mejor."])


registrar(Benchmark("memoria", "Memoria/RAG: recuperar, «no encontrado», no inventar", "andromeda", "memoria", "acierto",
                    "memory_eval (contexto de producción: add_memory_async) + RAG propio", {"rapido": 15, "estandar": 60, "completo": None}, 6,
                    en_rapido=True, ejecutar=run_memoria))
