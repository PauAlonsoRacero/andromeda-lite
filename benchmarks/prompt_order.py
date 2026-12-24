"""benchmarks/prompt_order.py — P5: orden del prompt «classic» vs «cache_friendly», con Ollama local.

20 conversaciones guionizadas de 8 turnos (preguntas del golden set de eval/ encadenadas), en ambos modos. Por turno se
registra el tiempo hasta el primer token (TTFT), prompt_eval_count y eval_count; al final, la calidad del último turno
con el juez de eval/quality_eval.py si se pasa --judge. Salida CSV (una fila por turno) y resumen con mediana y p95.

Uso (en el Mac, con Ollama en marcha):  python benchmarks/prompt_order.py --model gemma3:27b [--judge qwen3:8b] --out r.csv
No cambia el valor por defecto del flag; los resultados se documentan en docs/BENCH-prompt-order.md.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "backend"))
sys.path.insert(0, str(RAIZ))

from app.core.prompt_builder import PromptParts  # noqa: E402

MEMORIA = "Perfil: el usuario se llama Pau, estudia ASIR y prefiere respuestas directas en español."
DOCS = "Fragmento [1]: Andromeda es una app local que usa Ollama. Fragmento [2]: un solo modelo cargado a la vez."
AVISO = "Eres Andromeda, un asistente local. Responde en español. No inventes datos."


def guiones(n: int = 20, turnos: int = 8) -> list[list[str]]:
    gold = [json.loads(x)["prompt"] for x in (RAIZ / "eval" / "golden_set.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    return [[gold[(i * turnos + t) % len(gold)] for t in range(turnos)] for i in range(n)]


def p95(xs: list[float]) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(0.95 * (len(xs) - 1))))] if xs else 0.0


def _stream(url: str, model: str, prompt: str, num_ctx: int) -> tuple[float, int, int, str]:
    import httpx
    t0, ttft, texto, fin = time.perf_counter(), None, [], {}
    with httpx.stream("POST", f"{url}/api/generate", json={"model": model, "prompt": prompt, "raw": False, "stream": True,
                                                         "options": {"temperature": 0, "num_ctx": num_ctx, "num_predict": 200}},
                      timeout=600) as r:
        for linea in r.iter_lines():
            if not linea:
                continue
            d = json.loads(linea)
            if d.get("response") and ttft is None:
                ttft = time.perf_counter() - t0
            texto.append(d.get("response", ""))
            if d.get("done"):
                fin = d
    return (ttft or 0.0) * 1000, int(fin.get("prompt_eval_count") or 0), int(fin.get("eval_count") or 0), "".join(texto)


def run(model: str, url: str, out: Path, num_ctx: int, n: int, judge: str | None) -> dict:
    filas, resumen = [], {}
    for modo in ("classic", "cache_friendly"):
        for ci, g in enumerate(guiones(n)):
            historial = ""
            for ti, pregunta in enumerate(g):
                pp = PromptParts(notice=AVISO, memory=MEMORIA, documents=DOCS, history=historial, message=pregunta,
                                 meta={"prompt_order": modo})
                ttft, pe, ev, resp = _stream(url, model, pp.render(), num_ctx)
                cal = ""
                if judge and ti == len(g) - 1:
                    from eval.quality_eval import _ollama_generate, _parse_score
                    cal = _parse_score(_ollama_generate(judge, f"Puntúa de 1 a 10 esta respuesta a «{pregunta}»:\n{resp}"))[0]
                filas.append({"modo": modo, "conv": ci, "turno": ti, "ttft_ms": round(ttft, 1), "prompt_eval_count": pe,
                              "eval_count": ev, "calidad": cal})
                historial += f"Usuario: {pregunta}\nAsistente: {resp}\n"
        sel = [f for f in filas if f["modo"] == modo]
        resumen[modo] = {k: {"mediana": statistics.median(f[k] for f in sel), "p95": p95([f[k] for f in sel])}
                         for k in ("ttft_ms", "prompt_eval_count", "eval_count")}
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(filas[0]))
        w.writeheader()
        w.writerows(filas)
    return resumen


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="prompt_order")
    p.add_argument("--model", required=True)
    p.add_argument("--judge")
    p.add_argument("--url", default=os.environ.get("OLLAMA_HOST") or f"http://127.0.0.1:{os.environ.get('OLLAMA_PORT', '11434')}")
    p.add_argument("--num-ctx", type=int, required=True, help="el num_ctx que usa la app para ese modelo (no se inventa)")
    p.add_argument("--conversations", type=int, default=20)
    p.add_argument("--out", default="prompt_order.csv")
    a = p.parse_args(argv)
    print(json.dumps(run(a.model, a.url, Path(a.out), a.num_ctx, a.conversations, a.judge), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
