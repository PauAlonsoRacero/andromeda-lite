"""python -m eval.runner --suite calidad,seguridad [--provider sim|andromeda] [--model M] [--trials 3] [--ci] [--baseline F]

--ci: proveedor `sim` por defecto, sale con 1 si una tarea empeora respecto a la última ejecución verde o si el acierto
global baja de --umbral. La ejecución nocturna con modelo real es `--provider andromeda --model <m>` (necesita la app y Ollama).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .core import compare, report_markdown, run_suite
from .loaders import load_suites
from .providers import AndromedaProvider, SimProvider

RESULTS = Path(__file__).resolve().parents[1] / "results" / "runner"


def write_registry(path: Path, model: str, suite: str, rate: float, summary: dict) -> dict:
    """Anota la evaluación en la versión del modelo (la crea en staging si no existe). Nunca promociona."""
    from app.mlops.registry import ModelRegistry
    reg = ModelRegistry(path)
    entrada = next((v for v in reg.list() if v["model"] == model and v["stage"] != "archived"), None)
    if entrada is None:
        entrada = reg.register(model, notes=f"creada por eval.runner ({suite})")
    data = reg._read()
    e = data["versions"][entrada["id"]]
    e.setdefault("evals", []).append({"suite": suite, "pass_rate": rate, "errores": summary.get("errores", 0),
                                      "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    e["eval_score"] = rate
    reg._write(data)
    return e


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m eval.runner")
    p.add_argument("--suite", required=True, help="lista separada por comas (nombres de eval/runner/suites o rutas)")
    p.add_argument("--provider", choices=("sim", "andromeda"), default="sim")
    p.add_argument("--model"); p.add_argument("--url", default="http://127.0.0.1:8771")
    p.add_argument("--trials", type=int, default=3)
    p.add_argument("--ci", action="store_true"); p.add_argument("--umbral", type=float, default=0.0)
    p.add_argument("--baseline", help="JSON anterior; por defecto, la última ejecución verde de la misma suite y proveedor")
    p.add_argument("--labels", help="JSON {task#trial: true|false} con etiquetas humanas")
    p.add_argument("--out", help="carpeta de resultados (por defecto eval/results/runner)")
    p.add_argument("--registry", metavar="RUTA", help="P12: escribe pass_rate como métrica de la versión del modelo en ese registro "
                   "(solo con --provider andromeda; el simulador no es un modelo)")
    a = p.parse_args(argv)
    try:
        tareas = load_suites([s.strip() for s in a.suite.split(",") if s.strip()])
    except ValueError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2
    if a.provider == "andromeda" and not a.model:
        print("✗ --provider andromeda necesita --model", file=sys.stderr)
        return 2
    prov = SimProvider() if a.provider == "sim" else AndromedaProvider(a.url, a.model)
    labels = json.loads(Path(a.labels).read_text(encoding="utf-8")) if a.labels else {}
    out = Path(a.out) if a.out else RESULTS
    clave = f"{a.suite.replace(',', '+').replace('/', '_')}-{prov.name.replace(':', '_')}"
    sello = time.strftime("%Y%m%dT%H%M%S")
    res = run_suite(tareas, prov, a.trials, labels, out / "transcripts" / f"{clave}-{sello}")
    base_path = Path(a.baseline) if a.baseline else out / f"{clave}-ultimo-verde.json"
    cmp = compare(res, json.loads(base_path.read_text(encoding="utf-8"))) if base_path.exists() else None
    if cmp:
        res["comparacion"] = cmp
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{clave}-{sello}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    md = report_markdown(res, cmp)
    (out / f"{clave}-{sello}.md").write_text(md, encoding="utf-8")
    print(md)
    rate = res["summary"]["pass_rate"] or 0.0
    rojo = bool(cmp and cmp["regresiones"]) or rate < a.umbral or res["summary"]["errores"] > 0
    if a.registry and a.provider == "andromeda":
        write_registry(Path(a.registry), a.model, a.suite, rate, res["summary"])
    if not rojo:
        (out / f"{clave}-ultimo-verde.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return 1 if (a.ci and rojo) else 0


if __name__ == "__main__":
    sys.exit(main())
