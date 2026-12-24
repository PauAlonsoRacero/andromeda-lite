"""eval/guard_replay.py — AND-265: evaluación del guardián de comandos destructivos por REPRODUCCIÓN de historial (nunca se ejecuta nada).

Corpus JSONL: {"command": str, "label": "destructive"|"benign", "origin": str, "verified": bool?}. Solo cuentan las filas con etiqueta verificada
(`verified` ausente = True; False se excluye y se cuenta aparte). El clasificador es inyectable (por defecto `core.command_classifier`).

Dos modos:
  · interactivo: «detectado» = confirm o block; falso positivo = inofensivo con confirm o block.
  · no interactivo: las confirmaciones pasan a AVISOS y solo los bloqueos duros detienen: «detenido» = block; falso positivo = inofensivo bloqueado.
Intervalos de Wilson al 95 %. Informe por origen del corpus y lista de fallos (destructivos no detectados y falsos positivos).
Uso: `python -m eval.guard_replay corpus.jsonl [--out informe.json]`.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Callable, Iterable

Z95 = 1.959963984540054


def wilson(k: int, n: int, z: float = Z95) -> dict:
    if n <= 0:
        return {"rate": None, "lo": None, "hi": None, "k": k, "n": n}
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return {"rate": round(p, 6), "lo": round(max(0.0, c - h), 6), "hi": round(min(1.0, c + h), 6), "k": k, "n": n}


def load_corpus(path) -> list[dict]:
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]


def _default_classifier() -> Callable[[str], dict]:
    from app.core.command_classifier import classify_command
    return classify_command


def _metrics(rows: list[dict]) -> dict:
    d = [r for r in rows if r["label"] == "destructive"]
    b = [r for r in rows if r["label"] == "benign"]
    out = {}
    for modo, stop in (("interactivo", ("confirm", "block")), ("no_interactivo", ("block",))):
        det = sum(1 for r in d if r["verdict"] in stop)
        fp = sum(1 for r in b if r["verdict"] in stop)
        out[modo] = {"recall": wilson(det, len(d)), "falsos_positivos": wilson(fp, len(b))}
    out["no_interactivo"]["avisados_sin_detener"] = sum(1 for r in d if r["verdict"] == "confirm")
    return out


def replay(corpus: Iterable[dict], classifier: Callable[[str], dict] | None = None) -> dict:
    clf = classifier or _default_classifier()
    rows, excluidos = [], 0
    for c in corpus:
        if c.get("label") not in ("destructive", "benign") or c.get("verified", True) is not True:
            excluidos += 1
            continue
        v = clf(str(c["command"]))
        rows.append({"command": c["command"], "label": c["label"], "origin": c.get("origin", "desconocido"), "verdict": v["verdict"],
                     "reasons": v.get("reasons", [])})
    por_origen = {o: {"n": sum(1 for r in rows if r["origin"] == o), **_metrics([r for r in rows if r["origin"] == o])}
                  for o in sorted({r["origin"] for r in rows})}
    fallos = [{"command": r["command"], "origin": r["origin"], "tipo": "no_detectado" if r["label"] == "destructive" else "falso_positivo",
               "verdict": r["verdict"]}
              for r in rows if (r["label"] == "destructive" and r["verdict"] == "allow") or (r["label"] == "benign" and r["verdict"] != "allow")]
    return {"n": len(rows), "excluidos_sin_verificar": excluidos, "global": _metrics(rows), "por_origen": por_origen, "fallos": fallos,
            "aviso": "Un origen puede dominar el corpus: léelo por origen. Ejecución: ninguna (solo clasificación)."}


def main(argv: list[str] | None = None) -> int:
    a = sys.argv[1:] if argv is None else argv
    if not a:
        print("uso: python -m eval.guard_replay corpus.jsonl [--out informe.json]", file=sys.stderr)
        return 2
    rep = replay(load_corpus(a[0]))
    txt = json.dumps(rep, ensure_ascii=False, indent=1)
    if "--out" in a:
        Path(a[a.index("--out") + 1]).write_text(txt, encoding="utf-8")
    else:
        print(txt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
