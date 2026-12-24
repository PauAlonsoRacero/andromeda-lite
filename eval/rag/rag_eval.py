"""eval/rag/rag_eval.py — métricas del «RAG como herramienta» (P19) sobre un corpus pequeño en español.

recall@k y MRR del retriever (search_docs), abstención ([] cuando no hay base documental), y — con respuestas — fidelidad
(la frase clave está en lo recuperado) y % de respuestas con cita válida. Sin Ollama: BM25 puro (el híbrido con vectores
se mide en el Mac con --ollama). Uso: python eval/rag/rag_eval.py [--k 3] [--json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parents[1] / "backend"))

from app.core import project_rag as pr  # noqa: E402
from app.core.rag_tool import DocIndex, verify_citations  # noqa: E402


def corpus() -> list:
    out = []
    for p in sorted((AQUI / "corpus").glob("*.md")):
        out += pr.split_chunks(p.name, p.read_text(encoding="utf-8"))
    return out


def evaluate(k: int = 3, answers: dict | None = None) -> dict:
    idx = DocIndex(corpus())
    qs = [json.loads(x) for x in (AQUI / "queries.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    rec, rr, abst, fiel, citas = [], [], [], [], []
    for q in qs:
        hits = idx.search(q["q"], k=k, max_tokens=1200)
        rutas = [h.ruta for h in hits]
        if not q["rel"]:
            abst.append(not hits)
            continue
        rec.append(any(r in q["rel"] for r in rutas))
        pos = next((i + 1 for i, r in enumerate(rutas) if r in q["rel"]), None)
        rr.append(1 / pos if pos else 0.0)
        fiel.append(any(q["frase"].lower() in h.extracto.lower() for h in hits))
        if answers is not None:
            ok, _malas, _n = verify_citations(answers.get(q["q"], ""), {h.id for h in hits})
            citas.append(ok)
    m = lambda xs: round(sum(xs) / len(xs), 3) if xs else None   # noqa: E731
    return {"k": k, "preguntas": len(qs), f"recall@{k}": m(rec), "mrr": m(rr), "abstencion": m(abst),
            "fidelidad_recuperacion": m(fiel), "citas_validas": m(citas)}


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--k", type=int, default=3)
    a = p.parse_args(argv)
    r = evaluate(a.k)
    print(json.dumps(r, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
