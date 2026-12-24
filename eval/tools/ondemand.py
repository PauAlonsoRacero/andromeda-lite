"""Banco de medición de herramientas bajo demanda — Fase 13 · H1 (modo OFFLINE).

    python eval/tools/ondemand.py [--out eval/results/tools-ondemand-<fecha>.json]

Compara, con las MISMAS tareas, cuatro formas de ofrecer herramientas:
  A  todos los esquemas · B  selector anterior (coincidencia de palabras, copia fiel) · C  selector unificado (H2) · D  carga diferida (H3).
Mide SIN modelo: tokens de los esquemas ofrecidos (estimación 4 car./token), acierto de selección (¿está la herramienta que hace falta?)
y abstención (¿no ofrece nada cuando no hace falta?). NO mide éxito de tarea ni pass^3: eso necesita modelos reales (Ollama) y NO se ha
hecho; los campos salen como null. Catálogo sintético (ver ondemand_tasks.py). Con n=36 los intervalos son muy anchos: se imprime Wilson 95 %.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, os.environ.get("ANDROMEDA_EVAL_BACKEND") or str(ROOT / "backend"))
sys.path.insert(0, str(Path(__file__).parent))

from ondemand_tasks import CATALOG, TASKS, catalogo_grande  # noqa: E402

from app.mcp import tool_budget as tb  # noqa: E402
from app.mcp import tool_select as ts  # noqa: E402
from app.mcp.deferred import DeferredToolbox  # noqa: E402

_ESCRITURA = {"write_file", "edit_file", "create_directory", "move_file", "append_file", "delete_file", "make_dir", "create_file"}
_VACIAS = {"the", "and", "for", "with", "that", "this", "from", "into", "your", "you", "que", "para", "con", "por", "los", "las", "una", "uno",
           "del", "est", "tool", "tools", "use", "using", "file", "files", "returns", "given"}


def _palabras(texto: str) -> set[str]:
    texto = re.sub(r"[_\-]", " ", (texto or "").lower())
    return {w for w in re.findall(r"[a-záéíóúñ]{4,}", texto) if w not in _VACIAS}


def legacy_select(tools, prompt: str, k: int = 6) -> list:
    """Copia fiel del selector anterior a la Fase 13 (línea base B)."""
    p = (prompt or "").lower()
    palabras = _palabras(p)
    tiene_url = bool(re.search(r"https?://", p))
    pide_hora = bool(re.search(r"\b(hora|time|zona horaria|timezone|uhr|heure)\b", p))
    out = []
    for t in tools:
        if t.name in _ESCRITURA or t.server_id == "builtin-fs":
            continue
        puntos = len(palabras & _palabras(f"{t.name} {t.description}"))
        es_web = any(x in t.name.lower() for x in ("fetch", "navigate", "scrape", "browse", "puppeteer", "screenshot", "click"))
        if es_web and not tiene_url:
            continue
        if tiene_url and es_web:
            puntos += 3
        if pide_hora and "time" in t.name:
            puntos += 3
        if puntos >= 2 or (puntos >= 1 and len(palabras) <= 4):
            out.append((puntos, t))
    out.sort(key=lambda x: -x[0])
    return [t for _, t in out[:k]]


def wilson(ok: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if not n:
        return (0.0, 0.0)
    p = ok / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (round((c - h) / d, 3), round((c + h) / d, 3))


def run(params_b: float = 8.0) -> dict:
    full = tb.measure(CATALOG)["tokens"]
    modes: dict[str, dict] = {m: {"hits": 0, "needed": 0, "abst_ok": 0, "abst_n": 0, "tokens": [], "offered": []} for m in "ABCD"}
    detail = []
    for prompt, expected in TASKS:
        row = {"prompt": prompt, "expected": sorted(expected) if expected else None}
        for m in "ABCD":
            if m == "A":
                offered = list(CATALOG)
                toks = full
            elif m == "B":
                offered = legacy_select(CATALOG, prompt)
                toks = tb.measure(offered)["tokens"]
            elif m == "C":
                offered = ts.select(CATALOG, prompt, params_b=params_b)
                toks = tb.measure(offered)["tokens"]
            else:                                         # D: anuncio de nombres + esquemas de lo que una búsqueda con el propio mensaje cargaría
                box = DeferredToolbox(CATALOG, prompt)
                if ts.select(CATALOG, prompt, params_b=params_b):
                    box.search(prompt, 5)
                offered = box.loaded_tools()
                toks = tb.measure(offered)["tokens"] + (tb.est_tokens(box.announce() + box.search_tool_description()) if offered else 0)
            names = {t.name for t in offered}
            s = modes[m]
            s["tokens"].append(toks)
            s["offered"].append(len(offered))
            if expected:
                s["needed"] += 1
                s["hits"] += bool(names & expected)
            else:
                s["abst_n"] += 1
                s["abst_ok"] += not names if m != "A" else 0       # A ofrece siempre todo: nunca se abstiene
            row[m] = sorted(names)[:6]
        detail.append(row)
    res = {}
    for m, s in modes.items():
        res[m] = {
            "tokens_medios": round(sum(s["tokens"]) / len(s["tokens"]), 1), "herramientas_ofrecidas_medias": round(sum(s["offered"]) / len(s["offered"]), 1),
            "acierto_seleccion": f'{s["hits"]}/{s["needed"]}', "acierto_ic95": wilson(s["hits"], s["needed"]),
            "abstencion_correcta": f'{s["abst_ok"]}/{s["abst_n"]}', "abstencion_ic95": wilson(s["abst_ok"], s["abst_n"]),
            "exito_tarea": None, "pass3": None, "fallos_de_tipos": None,        # NO medido: requiere modelos reales
        }
    return {"fecha": time.strftime("%Y-%m-%d"), "modo": "offline (sin modelo)", "catalogo": "sintético", "n_tareas": len(TASKS),
            "tokens_catalogo_completo_estimado": full, "params_b_supuesto": params_b, "resultados": res, "detalle": detail,
            "aviso": "Sin modelos reales no se mide éxito ni pass^3; los umbrales de tool_budget NO se han recalibrado con estos datos."}


def table(r: dict) -> str:
    nombres = {"A": "A · todos los esquemas", "B": "B · selector anterior", "C": "C · selector unificado (H2)", "D": "D · carga diferida (H3, mejor caso)"}
    out = ["| Modo | Tokens medios | Herram. medias | Acierto | IC 95 % | Abstención | IC 95 % |", "|---|---:|---:|---|---|---|---|"]
    for m, v in r["resultados"].items():
        out.append(f'| {nombres[m]} | {v["tokens_medios"]} | {v["herramientas_ofrecidas_medias"]} | {v["acierto_seleccion"]} | {v["acierto_ic95"]} | '
                   f'{v["abstencion_correcta"]} | {v["abstencion_ic95"]} |')
    return "\n".join(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "eval/results" / f"tools-ondemand-{time.strftime('%Y%m%d')}.json"))
    ap.add_argument("--params-b", type=float, default=8.0)
    ap.add_argument("--mode", choices=["offline", "ollama"], default="offline")
    ap.add_argument("--model", default="qwen3:8b")
    ap.add_argument("--url", default="http://127.0.0.1:11434")
    ap.add_argument("--modes", default="A,B,C,D")
    ap.add_argument("--sweep", default="", help="p. ej. 4,8,16,31 → modos S4,S8,… (éxito frente al nº de herramientas ofrecidas)")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--temperature", type=float, default=0.3)
    ap.add_argument("--num-ctx", type=int, default=8192)
    ap.add_argument("--extra-tools", type=int, default=0, help="añade N herramientas sintéticas de relleno (catálogo grande, p. ej. 100)")
    ap.add_argument("--no-think", action="store_true", help="desactiva el razonamiento (think:false) en modelos que lo tienen; más rápido, menos fiel a producción")
    a = ap.parse_args()
    if a.mode == "ollama":
        from ondemand_live import run_live_sync
        modos = [m for m in a.modes.split(",") if m] if not a.sweep else [f"S{n}" for n in a.sweep.split(",")]
        etq = f"-x{a.extra_tools}" if a.extra_tools else ""
        out = a.out if "--out" in sys.argv else str(ROOT / "eval/results" / f"tools-live-{a.model.replace(':', '_')}{etq}-{time.strftime('%Y%m%d-%H%M')}.json")
        catalogo = catalogo_grande(a.extra_tools) if a.extra_tools else CATALOG
        r = run_live_sync(TASKS, catalogo, a.model, a.url, modos, a.reps, a.limit, {"temperature": a.temperature, "num_ctx": a.num_ctx, **({"think": False} if a.no_think else {})}, wilson)
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
        for m, v in r["resumen"].items():
            print(f'{m}: éxito {v["exito_por_intento"]["tasa"]} · pass^3 {v["pass3_necesarias"]["tasa"]} (abst. {v["pass3_abstencion"]["tasa"]}) · '
                  f'tokens/tarea {v["tokens_medios_por_tarea"]} · {v["segundos_medios"]} s/intento')
        print(f"\n{r['aviso']}\nGuardado en {out}  ← envíame este archivo")
        raise SystemExit(0)
    r = run(a.params_b)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
    print(table(r))
    print(f"\n{r['aviso']}\nGuardado en {a.out}")
