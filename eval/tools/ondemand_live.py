"""Banco de herramientas bajo demanda con MODELO REAL (Ollama) — Fase 13 · H1 (parte que faltaba).

    python eval/tools/ondemand.py --mode ollama --model qwen3:8b                # A,B,C,D · 3 repeticiones por tarea (≈ 1 h con un 8B)
    python eval/tools/ondemand.py --mode ollama --model qwen3:8b --reps 1 --limit 12 --modes A,C   # prueba rápida
    python eval/tools/ondemand.py --mode ollama --model qwen3:8b --modes A --sweep 4,8,16,31       # curva éxito vs nº de herramientas

Usa el MISMO código de producción (`MCPExecutor` + `mode.plan`), con un gestor MCP de mentira que devuelve «ok» (no toca nada, no
hay red). Éxito de una tarea = el modelo EJECUTÓ una herramienta aceptable con todos sus parámetros obligatorios (o, si no hacía falta
ninguna, no ejecutó ninguna). `pass^3` = acierta las 3 repeticiones. Tokens = `prompt_eval_count` + `eval_count` que cuenta Ollama.
LÍMITES: catálogo sintético (no los servidores reales); no se juzga la respuesta final, solo la elección y los argumentos; con n=36
los intervalos son anchos (se imprime Wilson 95 %); un solo modelo no generaliza a otros tamaños.
"""
from __future__ import annotations

import asyncio
import json
import random
import re
import time

import httpx

from app.mcp import mode as mode_mod
from app.mcp import tool_budget as tb
from app.mcp.deferred import SEARCH_NAME
from app.mcp.executor import MCPExecutor
from app.mcp.protocol import MCPResult

SYSTEM = "Eres Andromeda, un asistente local. Responde en español, breve y directo."
_THINK = re.compile(r"<think>.*?</think>", re.S)


class FakeManager:
    """Gestor MCP de mentira: las herramientas del catálogo sintético, que responden «ok» sin hacer nada."""

    def __init__(self, tools):
        self.tools = list(tools)
        self._all_tools = list(tools)

    def _load_config(self):
        # SEC-07: el banco mide si el modelo elige y llama bien a la herramienta, no los permisos. Como haría un usuario,
        # el conector falso declara sus herramientas en `read_only_tools` (sin eso, un conector no verificado pide permiso).
        servidores: dict = {}
        for t in self._all_tools:
            servidores.setdefault(getattr(t, "server_id", "fake"), {"read_only_tools": []})["read_only_tools"].append(t.name)
        return {"servers": servidores}

    async def call_tool(self, name, args):
        return MCPResult(tool_name=name, server_id="fake", content=[{"type": "text", "text": f"ok: {name} ejecutada con {json.dumps(args, ensure_ascii=False)[:120]}"}])


class LiveExecutor(MCPExecutor):
    """Igual que el de producción, pero registra lo que Ollama cuenta (tokens, tiempos) en cada llamada al modelo."""

    def __init__(self, *a, temperature: float = 0.3, num_ctx: int = 8192, num_predict: int = 2048, think: bool | None = None, **kw):
        super().__init__(*a, **kw)
        self.usage: list[dict] = []
        self._opts = {"temperature": temperature, "num_ctx": num_ctx, "num_predict": num_predict}
        self._think = think

    async def _call_model(self, model_name, system_prompt, messages, ollama_url):
        async with httpx.AsyncClient(trust_env=False) as c:
            body = {"model": model_name, "stream": False, "keep_alive": "30m", "options": self._opts,
                    "messages": [{"role": "system", "content": system_prompt}, *messages]}
            if self._think is not None:
                body["think"] = self._think                      # --no-think: qwen3 y similares dejan de razonar (mucho más rápido)
            r = await c.post(f"{ollama_url}/api/chat", json=body, timeout=600.0)
            r.raise_for_status()
            d = r.json()
        self.usage.append({k: d.get(k) for k in ("prompt_eval_count", "eval_count", "prompt_eval_duration", "total_duration")})
        return _THINK.sub("", (d.get("message") or {}).get("content", "")).strip()


def judge(task_expected, log, tools_by_name) -> tuple[bool, dict]:
    """(éxito, detalle). Ejecutada = no bloqueada ni con error. Con parámetros obligatorios presentes."""
    ejecutadas = [e for e in log if e["tool"] != SEARCH_NAME and not e["blocked"] and not e["is_error"]]
    fallos = [e for e in log if e["tool"] != SEARCH_NAME and (e["blocked"] or e["is_error"])]
    busquedas = [e for e in log if e["tool"] == SEARCH_NAME]
    det = {"llamadas": len(ejecutadas), "fallidas": len(fallos), "busquedas": len(busquedas), "herramientas": [e["tool"] for e in ejecutadas]}
    if not task_expected:
        return (not ejecutadas), det
    for e in ejecutadas:
        if e["tool"] in task_expected:
            req = (getattr(tools_by_name.get(e["tool"]), "input_schema", None) or {}).get("required", [])
            if isinstance(e["input"], dict) and all(k in e["input"] and e["input"][k] not in (None, "") for k in req):
                return True, det
    return False, det


def build_tools(mode: str, prompt: str, expected, catalog, model: str, num_ctx: int, rng: random.Random):
    """(tools|None, deferred|None) según el modo. `S<N>`: N herramientas (la necesaria + distractores)."""
    if mode == "A":
        return list(catalog), None
    if mode == "B":
        from ondemand import legacy_select
        return legacy_select(catalog, prompt), None
    if mode == "C":
        return mode_mod.plan(catalog, prompt, model, mode="select", num_ctx=num_ctx)[1], None
    if mode == "D":
        _m, tools, box = mode_mod.plan(catalog, prompt, model, mode="on_demand", num_ctx=num_ctx)
        return tools, box
    if mode.startswith("S"):
        n = int(mode[1:])
        need = [t for t in catalog if expected and t.name in expected][:1]
        rest = [t for t in catalog if t not in need]
        rng.shuffle(rest)
        pool = need + rest[: max(0, n - len(need))]
        rng.shuffle(pool)
        return pool, None
    raise ValueError(mode)


async def run_one(mode, task, rep, catalog, model, url, opts, rng):
    prompt, expected = task
    tools, box = build_tools(mode, prompt, expected, catalog, model, opts["num_ctx"], rng)
    ex = LiveExecutor(FakeManager(catalog), tools=tools, deferred=box, temperature=opts["temperature"], num_ctx=opts["num_ctx"], think=opts.get("think"))
    t0 = time.perf_counter()
    try:
        texto, log = await ex.run_with_tools(prompt, model, SYSTEM, url, max_tool_rounds=4)
    except Exception as exc:                                              # noqa: BLE001
        return {"ok": False, "error": str(exc)[:200], "tokens": 0, "seconds": 0.0}
    ok, det = judge(expected, log, {t.name: t for t in catalog})
    toks = sum((u.get("prompt_eval_count") or 0) + (u.get("eval_count") or 0) for u in ex.usage)
    return {"ok": ok, **det, "tokens": toks, "prompt_tokens": sum(u.get("prompt_eval_count") or 0 for u in ex.usage),
            "seconds": round(time.perf_counter() - t0, 2), "texto": texto[:200] if not ok else ""}


async def check_ollama(url: str, model: str) -> None:
    try:
        async with httpx.AsyncClient(trust_env=False) as c:
            r = await c.get(f"{url}/api/tags", timeout=5.0)
            r.raise_for_status()
    except Exception as exc:                                              # noqa: BLE001
        raise SystemExit(f"No puedo hablar con Ollama en {url} ({exc}). Arráncalo (`ollama serve`) o pasa --url.") from exc
    names = {m.get("name") for m in r.json().get("models", [])} | {(m.get("name") or "").split(":")[0] for m in r.json().get("models", [])}
    if model not in names:
        raise SystemExit(f"El modelo «{model}» no está instalado. Instálalo con `ollama pull {model}`. Instalados: {sorted(n for n in names if n)}")


def summarize(per_mode: dict, wilson) -> dict:
    out = {}
    for m, rows in per_mode.items():
        need = [r for r in rows if r["expected"]]
        abst = [r for r in rows if not r["expected"]]

        def rate(group, key):
            n = len(group)
            k = sum(1 for g in group if key(g))
            return {"n": n, "k": k, "tasa": round(k / n, 3) if n else None, "ic95": wilson(k, n)}
        reps_ok = [x["ok"] for r in rows for x in r["reps"]]
        toks = [x["tokens"] for r in rows for x in r["reps"]]
        out[m] = {
            "exito_por_intento": {"n": len(reps_ok), "k": sum(reps_ok), "tasa": round(sum(reps_ok) / len(reps_ok), 3) if reps_ok else None,
                                  "ic95": wilson(sum(reps_ok), len(reps_ok))},
            "pass3_necesarias": rate(need, lambda r: all(x["ok"] for x in r["reps"])),
            "pass3_abstencion": rate(abst, lambda r: all(x["ok"] for x in r["reps"])),
            "tokens_medios_por_tarea": round(sum(toks) / max(1, len(rows)) / max(1, len(rows[0]["reps"]) if rows else 1), 1),
            "segundos_medios": round(sum(x["seconds"] for r in rows for x in r["reps"]) / max(1, len(reps_ok)), 2),
            "intentos_con_llamada_fallida": sum(1 for r in rows for x in r["reps"] if x.get("fallidas")),
            "busquedas_medias": round(sum(x.get("busquedas", 0) for r in rows for x in r["reps"]) / max(1, len(reps_ok)), 2),
            "errores_de_ollama": sum(1 for r in rows for x in r["reps"] if x.get("error")),
        }
    return out


async def run_live(tasks, catalog, model, url, modes, reps, limit, opts, wilson, seed=7) -> dict:
    await check_ollama(url, model)
    rng = random.Random(seed)
    tasks = tasks[:limit] if limit else tasks
    per_mode: dict[str, list] = {m: [] for m in modes}
    total = len(tasks) * len(modes) * reps
    hecho = 0
    t0 = time.perf_counter()
    for m in modes:
        for task in tasks:
            fila = {"prompt": task[0], "expected": sorted(task[1]) if task[1] else None, "reps": []}
            for rep in range(reps):
                fila["reps"].append(await run_one(m, task, rep, catalog, model, url, opts, rng))
                hecho += 1
                if hecho % 10 == 0:
                    el = time.perf_counter() - t0
                    print(f"  {hecho}/{total} · {el / 60:.1f} min · quedan ≈{el / hecho * (total - hecho) / 60:.0f} min", flush=True)
            per_mode[m].append(fila)
    return {"modelo": model, "params_b": tb.parse_params_b(model), "modos": modes, "reps": reps, "n_tareas": len(tasks), "opciones": opts,
            "resumen": summarize(per_mode, wilson), "detalle": per_mode,
            "aviso": "Catálogo sintético; se juzga elección y argumentos, no la respuesta final. Intervalos anchos con n pequeño."}


def run_live_sync(*a, **kw) -> dict:
    return asyncio.run(run_live(*a, **kw))
