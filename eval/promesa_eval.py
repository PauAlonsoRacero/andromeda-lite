"""HAR-04 · precisión y recuperación de la heurística «promete y no hace» (`agent.loop.promete_sin_hacer`) sobre un corpus etiquetado.

El corpus (eval/promesa_corpus.jsonl) lo escribió una persona a mano: promesas reales vistas en los registros, respuestas normales y casos
límite (ofertas condicionales, explicaciones, mensajes citados). NO es una muestra aleatoria: sirve para vigilar regresiones y medir
falsos positivos conocidos, no para estimar la tasa real en producción.

    python -m eval.promesa_eval            # guarda eval/results/promesa-<fecha>.json
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "backend"))
CORPUS = RAIZ / "eval" / "promesa_corpus.jsonl"
RESULTS = RAIZ / "eval" / "results"


def load(path: Path = CORPUS) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def measure(rows: list[dict] | None = None, detector=None) -> dict:
    from app.agent.loop import promete_sin_hacer
    detector = detector or promete_sin_hacer
    rows = rows if rows is not None else load()
    tp = fp = fn = tn = 0
    errores = {"falsos_positivos": [], "falsos_negativos": []}
    for r in rows:
        pred = bool(detector(r["text"]))
        if pred and r["label"]:
            tp += 1
        elif pred and not r["label"]:
            fp += 1
            errores["falsos_positivos"].append({"text": r["text"], "kind": r.get("kind")})
        elif not pred and r["label"]:
            fn += 1
            errores["falsos_negativos"].append({"text": r["text"], "kind": r.get("kind")})
        else:
            tn += 1
    div = lambda a, b: round(a / b, 4) if b else 0.0  # noqa: E731
    p, rec = div(tp, tp + fp), div(tp, tp + fn)
    return {"date": time.strftime("%Y-%m-%d %H:%M"), "n": len(rows), "positivos": tp + fn, "negativos": tn + fp,
            "tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision": p, "recall": rec, "f1": div(2 * p * rec, p + rec),
            "fp_rate": div(fp, fp + tn), "errores": errores,
            "note": "Corpus etiquetado a mano (no aleatorio): vigila regresiones, no estima la tasa real."}


def save(rep: dict, outdir: Path = RESULTS) -> Path:
    outdir.mkdir(parents=True, exist_ok=True)
    p = outdir / f"promesa-{time.strftime('%Y%m%d-%H%M')}.json"
    p.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return p


if __name__ == "__main__":
    rep = measure()
    print(save(rep), {k: rep[k] for k in ("n", "precision", "recall", "f1", "fp_rate")})
    for e in rep["errores"]["falsos_positivos"] + rep["errores"]["falsos_negativos"]:
        print("  ✗", e)
