"""eval/codemode_eval.py — comparador del modo código (P46): 20 tareas multiherramienta, con y sin modo código.

Tres familias: buscar en N archivos, agregar resultados web, cruzar CSV. Datos sintéticos y deterministas.
  --oracle  (por defecto, sin Ollama): ejecuta el script de referencia en modo código y lo compara con el modo clásico,
            en el que TODOS los resultados intermedios entran al contexto. Mide tokens de entrada, latencia y exactitud.
  --model M (con Ollama): el modelo escribe el script (modo código) o llama a las herramientas una a una (clásico).
Salida: JSON con medianas por modo.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "backend"))

from app.agent import codemode as cm  # noqa: E402

TOOLS = [cm.ToolSpec("read_file", "Lee un archivo del proyecto", {"path": "string"}, True),
         cm.ToolSpec("web_search", "Busca en la web y devuelve resultados", {"q": "string"}, True),
         cm.ToolSpec("read_csv", "Devuelve un CSV como texto", {"name": "string"}, True)]


def _archivo(i: int) -> str:
    return "\n".join(f"línea {j} " + ("TODO arreglar" if (i * 7 + j) % 13 == 0 else "ok") for j in range(400))


def _web(q: str) -> str:
    return json.dumps([{"title": f"{q} {k}", "score": (len(q) * 31 + k * 17) % 100, "body": "texto " * 80} for k in range(8)])


def _csv(name: str) -> str:
    n = 300
    if name == "clientes":
        return "id,pais\n" + "\n".join(f"{i},{['ES', 'FR', 'DE'][i % 3]}" for i in range(n))
    return "id,importe\n" + "\n".join(f"{i},{(i * 13) % 97}" for i in range(n))


async def resolver(nombre: str, args: dict) -> str:
    if nombre == "read_file":
        return _archivo(int(str(args["path"]).strip("f.txt") or 0))
    if nombre == "web_search":
        return _web(str(args["q"]))
    return _csv(str(args["name"]))


def tareas() -> list[dict]:
    t = []
    for n in (3, 4, 5, 6, 8, 10, 12):                    # 7: buscar en N archivos
        esperado = sum(_archivo(i).count("TODO") for i in range(n))
        t.append({"id": f"grep_{n}", "prompt": f"¿Cuántos TODO hay en f0.txt … f{n - 1}.txt?", "esperado": str(esperado),
                  "llamadas": [("read_file", {"path": f"f{i}.txt"}) for i in range(n)],
                  "script": f"print(sum(read_file(path=f'f{{i}}.txt').count('TODO') for i in range({n})))"})
    for qs in (["a", "bb"], ["x", "yy", "zzz"], ["rust", "go"], ["ollama", "mlx", "vllm"], ["uno", "dos", "tres", "cuatro"],
               ["sol", "luna"], ["mar", "rio", "lago"]):             # 7: agregar resultados web
        mejor = max((r for q in qs for r in json.loads(_web(q))), key=lambda r: r["score"])["title"]
        t.append({"id": "web_" + "_".join(qs), "prompt": f"Busca {', '.join(qs)} y dime el título con más puntuación",
                  "esperado": mejor, "llamadas": [("web_search", {"q": q}) for q in qs],
                  "script": f"import json\nrs=[r for q in {qs!r} for r in json.loads(web_search(q=q))]\nprint(max(rs,key=lambda r:r['score'])['title'])"})
    for pais in ("ES", "FR", "DE", "ES", "FR", "DE"):                # 6: cruzar CSV
        umbral = {"ES": 10, "FR": 40, "DE": 70}[pais] + len(t) % 5
        cl = {int(a): b for a, b in (x.split(",") for x in _csv("clientes").splitlines()[1:])}
        total = sum(int(b) for a, b in (x.split(",") for x in _csv("pedidos").splitlines()[1:]) if cl[int(a)] == pais and int(b) > umbral)
        t.append({"id": f"csv_{pais}_{umbral}", "prompt": f"Suma de importes > {umbral} de clientes de {pais}", "esperado": str(total),
                  "llamadas": [("read_csv", {"name": "clientes"}), ("read_csv", {"name": "pedidos"})],
                  "script": ("c={int(a):b for a,b in (x.split(',') for x in read_csv(name='clientes').splitlines()[1:])}\n"
                             f"print(sum(int(b) for a,b in (x.split(',') for x in read_csv(name='pedidos').splitlines()[1:]) "
                             f"if c[int(a)]=={pais!r} and int(b)>{umbral}))")})
    return t


def _tok(s: str) -> int:
    return int(len(s) / 3.2) + 1


async def oracle() -> dict:
    filas = []
    for t in tareas():
        t0 = time.perf_counter()
        r = await cm.run(t["script"], TOOLS, resolver, use_os_sandbox=False)
        ms_code = (time.perf_counter() - t0) * 1000
        t1 = time.perf_counter()
        clasico = "".join([await resolver(n, a) for n, a in t["llamadas"]])
        ms_cl = (time.perf_counter() - t1) * 1000
        filas.append({"id": t["id"], "ok": r.ok and r.output.strip() == t["esperado"],
                      "tokens_contexto_codigo": _tok(t["script"]) + _tok(r.output),
                      "tokens_contexto_clasico": _tok(clasico), "ms_codigo": round(ms_code, 1), "ms_clasico": round(ms_cl, 1)})
    med = lambda k: statistics.median(f[k] for f in filas)     # noqa: E731
    return {"modo": "oracle", "tareas": len(filas), "exactitud_codigo": sum(f["ok"] for f in filas) / len(filas),
            "mediana_tokens_codigo": med("tokens_contexto_codigo"), "mediana_tokens_clasico": med("tokens_contexto_clasico"),
            "mediana_ms_codigo": med("ms_codigo"), "filas": filas,
            "nota": "oracle mide el ahorro de contexto con el script ideal; la exactitud real del modelo requiere --model"}


async def con_modelo(model: str, url: str) -> dict:
    """Modo código: el modelo escribe el script con los stubs. Clásico: llama a las herramientas una a una (tool calling)."""
    import re

    import httpx
    from app.core.agent_loop import Limits, run_loop

    tools_api = [{"type": "function", "function": {"name": t.name, "description": t.description,
                  "parameters": {"type": "object", "properties": {k: {"type": v} for k, v in t.params.items()}}}} for t in TOOLS]
    filas = []
    async with httpx.AsyncClient(base_url=url, timeout=300) as c:
        async def chat(msgs, tools=None):
            r = (await c.post("/api/chat", json={"model": model, "messages": msgs, "stream": False, "tools": tools or None,
                                                 "options": {"temperature": 0}})).json()
            m = r.get("message") or {}
            calls = [{"name": tc["function"]["name"], "args": tc["function"].get("arguments") or {}} for tc in m.get("tool_calls") or []]
            return {"content": m.get("content", ""), "tool_calls": calls, "tokens": r.get("prompt_eval_count", 0)}, r
        for t in tareas():
            t0 = time.perf_counter()
            r, raw = await chat([{"role": "system", "content": "Escribe SOLO un bloque ```python``` que use estas funciones y haga "
                                  "print() del resultado final, sin nada más.\n" + cm.stubs(TOOLS)},
                                 {"role": "user", "content": t["prompt"]}])
            m = re.search(r"```(?:python)?\n(.*?)```", r["content"], re.S)
            res = await cm.run(m.group(1) if m else r["content"], TOOLS, resolver)
            ms_c, tok_c = (time.perf_counter() - t0) * 1000, raw.get("prompt_eval_count", 0) + raw.get("eval_count", 0)
            t1, tok_cl = time.perf_counter(), 0

            async def mdl(msgs):
                nonlocal tok_cl
                rr, raw2 = await chat(msgs, tools_api)
                tok_cl += raw2.get("prompt_eval_count", 0) + raw2.get("eval_count", 0)
                return rr
            lr = await run_loop([{"role": "user", "content": t["prompt"] + " Responde solo con el resultado."}], mdl, resolver,
                                limits=Limits(max_iter=15), result_max_chars=10 ** 6)
            filas.append({"id": t["id"], "ok_codigo": res.ok and res.output.strip() == t["esperado"],
                          "ok_clasico": t["esperado"] in lr.text, "tokens_codigo": tok_c, "tokens_clasico": tok_cl,
                          "ms_codigo": round(ms_c), "ms_clasico": round((time.perf_counter() - t1) * 1000)})
    med = lambda k: statistics.median(f[k] for f in filas)     # noqa: E731
    return {"modo": "modelo", "modelo": model, "tareas": len(filas),
            "exactitud_codigo": sum(f["ok_codigo"] for f in filas) / len(filas),
            "exactitud_clasico": sum(f["ok_clasico"] for f in filas) / len(filas),
            "mediana_tokens_codigo": med("tokens_codigo"), "mediana_tokens_clasico": med("tokens_clasico"),
            "mediana_ms_codigo": med("ms_codigo"), "mediana_ms_clasico": med("ms_clasico"), "filas": filas}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="andromeda eval codemode")
    p.add_argument("--model", help="modelo de Ollama (sin él, modo oracle)")
    p.add_argument("--url", default=os.environ.get("OLLAMA_HOST") or f"http://127.0.0.1:{os.environ.get('OLLAMA_PORT', '11434')}")
    p.add_argument("--out")
    a = p.parse_args(argv)
    res = asyncio.run(con_modelo(a.model, a.url) if a.model else oracle())
    txt = json.dumps(res, ensure_ascii=False, indent=2)
    if a.out:
        Path(a.out).write_text(txt, encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k != "filas"}, ensure_ascii=False))
    return 0 if a.model or res["exactitud_codigo"] == 1.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
