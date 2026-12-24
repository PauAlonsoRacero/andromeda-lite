#!/usr/bin/env python3
"""tool_loop_bench — banco SIMULADO y determinista de las mejoras de tool calling/bucle del 1-dic (TC-FEW, TC-FAM, TC-REF, TC-RES).

Cada escenario reproduce un fallo REAL del banco del 26-nov con un «modelo» guionizado y mide, con la mejora encendida y apagada
(variable de entorno), éxito, llamadas al modelo y tokens del prompt (caracteres/4). IMPORTANTE: el modelo falso está escrito para
reaccionar al mecanismo (imita un ejemplo, corrige con el esquema, repite si se le avisa): demuestra que el mecanismo funciona y
cuesta lo que dice, NO que un modelo real lo aproveche. Eso se mide en el Mac (notebooks/andromeda-pruebas-mac-30nov.ipynb, sección 23).

  python -m eval.tool_loop_bench            # tabla A/B
  python -m eval.tool_loop_bench --ci       # sale con 1 si alguna mejora no mejora o empeora algo
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
for _p in (str(RAIZ / "backend"), str(RAIZ)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

ENV = {"fewshot": "ANDROMEDA_FEWSHOT", "familia": "ANDROMEDA_FAMILY_PROFILE", "reflexion": "ANDROMEDA_REFLECT", "resultado": "ANDROMEDA_RESULT_CHECK"}


@contextlib.contextmanager
def _entorno(**kv):
    previo = {k: os.environ.get(k) for k in kv}
    os.environ.update({k: v for k, v in kv.items() if v is not None})
    try:
        yield
    finally:
        for k, v in previo.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _ws(archivos: dict | None = None):
    from app.core.workspace import Workspace
    root = Path(tempfile.mkdtemp(prefix="tlb-")) / "ws"
    root.mkdir()
    for rel, txt in (archivos or {}).items():
        (root / rel).write_text(txt, encoding="utf-8")
    w = Workspace(root=root.resolve())
    w.checkpoint = w.versions.begin("bench", "tlb", "agente")
    return w


def _tok(msgs) -> int:
    return sum(len(str(m.get("content") or "")) for m in msgs) // 4


# ── escenario 1 · sin_llamada en structured (flint, mimo, gemma4, gemma3: ambigua-1, multi-correo-2, simple-leer-0) ──────────────────
PETICIONES = [("Lee el archivo notas.txt", "read_file"), ("busca en los archivos la palabra presupuesto", "search_files"),
              ("lista la carpeta del proyecto", "list_dir"), ("crea el archivo hola.txt con un saludo", "write_file")]


async def _fewshot(model: str, prompt: str, esperado: str) -> dict:
    from app.agent.loop import AgentLoop, ModelReply
    from app.agent.tools import ToolContext, default_registry
    visto = {"tok": 0, "llamadas": 0}

    async def chat(msgs, opts):
        visto["llamadas"] += 1
        visto["tok"] += _tok(msgs)
        sistema = msgs[0]["content"]
        # «Modelo» imitador: describe lo que haría salvo que el aviso le muestre cómo se llama (patrón sin_llamada del 26-nov).
        m = re.search(r'Ejemplo de llamada correcta.*?\n\s*\{"message": "", "tool_calls": \[\{"name": "(\w+)"', sistema, re.S)
        if m and visto["llamadas"] == 1:
            return ModelReply(content=json.dumps({"message": "", "tool_calls": [{"name": m.group(1), "arguments": {}}]}))
        return ModelReply(content=json.dumps({"message": "Listo.", "tool_calls": []}))
    lp = AgentLoop(default_registry(), chat, ToolContext(_ws({"notas.txt": "x"})), tool_mode="structured", max_rounds=4, model=model, claims_check=False)
    await lp.run([{"role": "user", "content": prompt}])
    llamo = [e["name"] for e in lp.events if e.get("type") == "tool"]
    return {"exito": bool(llamo) and llamo[0] == esperado, "llamadas_modelo": visto["llamadas"], "tokens_prompt": visto["tok"]}


# ── escenario 2 · argumentos_invalidos repetidos (phi3.5, mimo): con args malos dos veces se bloqueaba la herramienta ───────────────
async def _reflexion() -> dict:
    from app.agent.loop import AgentLoop, ModelReply
    from app.agent.tools import Tool, ToolContext, default_registry
    done = []
    reg = default_registry()
    reg.register(Tool("fijar_alarma", "Programa una alarma.", {"type": "object", "properties": {
        "hora": {"type": "string", "description": "HH:MM"}, "etiqueta": {"type": "string"}}, "required": ["hora", "etiqueta"]},
        lambda c, a: done.append(a) or "Alarma programada.", read_only=False))
    visto = {"n": 0, "tok": 0}

    async def chat(msgs, opts):
        visto["n"] += 1
        visto["tok"] += _tok(msgs)
        ult = " ".join(str(m.get("content") or "") for m in msgs[-3:])
        if "Esquema de" in ult:                         # solo corrige si el aviso le da el esquema (mecanismo, no un modelo real)
            return ModelReply("", tool_calls=[{"name": "fijar_alarma", "arguments": {"hora": "07:30", "etiqueta": "gym"}}])
        if done:
            return ModelReply("Hecho.")
        return ModelReply("", tool_calls=[{"name": "fijar_alarma", "arguments": {"cuando": "7"}}])
    lp = AgentLoop(reg, chat, ToolContext(_ws()), tool_mode="native", max_rounds=10, claims_check=False)
    r = await lp.run([{"role": "user", "content": "pon una alarma a las 7:30 que diga gym"}])
    return {"exito": bool(done) and r.stop_reason != "tool_errors", "llamadas_modelo": visto["n"], "tokens_prompt": visto["tok"], "parada": r.stop_reason}


# ── escenario 3 · edit_sin_coincidencia y «Hecho.» (lfm2.5 pagina_basica, gemma3:27b corregir_off_by_one) ───────────────────────────
async def _resultado() -> dict:
    from app.agent.loop import AgentLoop, ModelReply
    from app.agent.tools import ToolContext, default_registry
    ws = _ws({"lista.py": "def ultimos(xs):\n    return xs[-1:]\n"})
    visto = {"n": 0, "tok": 0}
    guion = iter([
        [{"name": "edit_file", "arguments": {"path": "lista.py", "find": "return xs[-2]", "replace": "return xs[-2:]"}}],   # no existe
        None,                                                                                                                  # «Hecho.»
    ])

    async def chat(msgs, opts):
        visto["n"] += 1
        visto["tok"] += _tok(msgs)
        if "Antes de dar la tarea por hecha" in str(msgs[-1].get("content")):               # aviso del bucle: lee y repite bien
            return ModelReply("", tool_calls=[{"name": "edit_file", "arguments": {"path": "lista.py", "find": "return xs[-1:]", "replace": "return xs[-2:]"}}])
        paso = next(guion, "fin")
        if paso is None or paso == "fin":
            return ModelReply("Hecho, ya devuelve los dos últimos.")
        return ModelReply("", tool_calls=paso)
    lp = AgentLoop(default_registry(), chat, ToolContext(ws), tool_mode="native", max_rounds=8, claims_check=False)
    await lp.run([{"role": "user", "content": "haz que ultimos() devuelva los dos últimos elementos"}])
    return {"exito": "xs[-2:]" in (ws.root / "lista.py").read_text(encoding="utf-8"), "llamadas_modelo": visto["n"], "tokens_prompt": visto["tok"]}


# ── escenario 4 · ficha de familia (hipótesis) ────────────────────────────────────────────────────────────────────────────────────
def familia() -> dict:
    from app.agent import family_profile
    nuevos = ["gemma4:12b", "qwen3.5:9b", "phi4-mini:3.8b", "granite4.1:3b", "ministral-3:3b", "devstral-small-2:24b"]
    return {m: (family_profile.perfil(m) or {}).get("familia") for m in nuevos}


def _media(filas: list[dict]) -> dict:
    n = len(filas)
    return {"n": n, "exito": round(sum(f["exito"] for f in filas) / n, 3), "llamadas_modelo": round(sum(f["llamadas_modelo"] for f in filas) / n, 2),
            "tokens_prompt": round(sum(f["tokens_prompt"] for f in filas) / n)}


def medir() -> dict:
    out = {}
    for modelo in ("phi4-mini:3.8b", "gemma4:12b"):
        for estado, val in (("antes", "0"), ("despues", None)):
            with _entorno(ANDROMEDA_FEWSHOT=val, ANDROMEDA_FAMILY_PROFILE=val):
                filas = [asyncio.run(_fewshot(modelo, p, e)) for p, e in PETICIONES]
            out[f"fewshot·{modelo}·{estado}"] = _media(filas)
    for nombre, fn, var in (("reflexion", _reflexion, "ANDROMEDA_REFLECT"), ("resultado", _resultado, "ANDROMEDA_RESULT_CHECK")):
        for estado, val in (("antes", "0"), ("despues", None)):
            with _entorno(**{var: val}):
                out[f"{nombre}·{estado}"] = _media([asyncio.run(fn())])
    out["familia"] = familia()
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ci", action="store_true")
    a = ap.parse_args(argv)
    r = medir()
    for k, v in r.items():
        print(f"{k:34} {json.dumps(v, ensure_ascii=False)}")
    if a.ci:
        malos = [k.rsplit("·", 1)[0] for k in r if k.endswith("·despues") and r[k]["exito"] < r[k.replace("despues", "antes")]["exito"]]
        mejoran = [k for k in r if k.endswith("·despues") and r[k]["exito"] > r[k.replace("despues", "antes")]["exito"]]
        if malos or not mejoran:
            print("CI: una mejora empeora el éxito o ninguna mejora", malos)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
