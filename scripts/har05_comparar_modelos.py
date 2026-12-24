#!/usr/bin/env python3
"""har05_comparar_modelos.py — ejecuta el ensayo HAR-05 con CADA modelo de tu Ollama y escribe una tabla comparativa.

  .venv/bin/python scripts/har05_comparar_modelos.py                       # todos los modelos instalados (sin embeddings)
  .venv/bin/python scripts/har05_comparar_modelos.py --modelos gemma4:12b lfm2.5:24b
  .venv/bin/python scripts/har05_comparar_modelos.py --sin phi3.5:3.8b

Un modelo a la vez (Ollama descarga el anterior). Salida: eval/results/har05-comparativa-<fecha>.md/.json. Códigos: 0 ok · 2 uso · 3 Ollama no responde.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess  # nosec B404
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "eval" / "results"
METRICAS = ["scenario_pass_rate", "turn_pass_rate", "tool_success_rate", "malformed_per_call", "false_claims", "approval_violations",
            "latency_p95_s", "ttft_p95_s", "tokens_per_s_median", "rss_growth_mb", "ollama_loaded_mb"]


def modelos_instalados() -> list[str]:
    base = os.environ.get("OLLAMA_HOST", "127.0.0.1:11434")
    base = base if base.startswith("http") else "http://" + base
    try:
        with urllib.request.urlopen(base.rstrip("/") + "/api/tags", timeout=5) as r:  # nosec B310
            datos = json.load(r)
    except Exception as exc:
        print(f"Ollama no responde en {base}: {exc}", file=sys.stderr)
        raise SystemExit(3) from exc
    out = [m["name"] for m in datos.get("models", [])]
    return [m for m in out if not any(k in m.lower() for k in ("embed", "bge", "minilm"))]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modelos", nargs="+")
    ap.add_argument("--sin", nargs="+", default=[])
    a = ap.parse_args(argv)
    modelos = [m for m in (a.modelos or modelos_instalados()) if m not in a.sin]
    if not modelos:
        print("No hay modelos que ensayar.", file=sys.stderr)
        return 2
    RES.mkdir(parents=True, exist_ok=True)
    filas = {}
    for m in modelos:
        print(f"\n=== {m} ===", flush=True)
        antes = set(RES.glob("har05-ollama-real-*.json"))
        subprocess.run([sys.executable, str(ROOT / "scripts" / "har05_ensayo.py"), "--ollama-real", "--model", m], check=False)  # nosec B603
        nuevos = sorted(set(RES.glob("har05-ollama-real-*.json")) - antes, key=lambda p: p.stat().st_mtime)
        if not nuevos:
            filas[m] = {"veredicto": "SIN INFORME"}
            continue
        inf = json.loads(nuevos[-1].read_text(encoding="utf-8"))
        res = inf.get("summary") or inf.get("resumen") or {}
        filas[m] = {"veredicto": inf.get("verdict", "?"), **{k: res.get(k) for k in METRICAS}, "informe": nuevos[-1].name}
    sello = time.strftime("%Y%m%d-%H%M%S")
    (RES / f"har05-comparativa-{sello}.json").write_text(json.dumps(filas, indent=1, ensure_ascii=False), encoding="utf-8")
    L = ["# HAR-05 · comparativa de modelos", "", "| modelo | veredicto | " + " | ".join(METRICAS) + " |", "|---|---|" + "---|" * len(METRICAS)]
    for m, f in filas.items():
        L.append(f"| `{m}` | {f.get('veredicto')} | " + " | ".join(str(f.get(k, "—")) for k in METRICAS) + " |")
    L += ["", "Umbrales = hipótesis (`config/har05_aceptacion.json`). Una sola ejecución por modelo: no concluyas con diferencias pequeñas."]
    md = RES / f"har05-comparativa-{sello}.md"
    md.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))
    print(f"\nGuardado en {md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
