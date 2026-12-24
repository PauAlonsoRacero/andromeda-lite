"""Evaluación de memoria («mini-LongMemEval-es», §4.17-6).

    python eval/memory/run.py --mode text|hash [--tag baseline] [--k 3]

IMPORTANTE (honestidad): este runner NO usa un modelo de embeddings real (en CI no hay Ollama).
  · modo `text`: sin vectores → mide el camino de respaldo por palabras.
  · modo `hash`: vectores de «bolsa de palabras con hash» deterministas → mide la plomería y el ranking
    léxico, NO la calidad semántica de nomic/qwen3/bge. Para eso hay que lanzar `--mode ollama`
    (necesita Ollama y el modelo instalados) en la máquina de Pau.
Los resultados se guardan en eval/results/ (no versionado).
"""
from __future__ import annotations

import argparse
import asyncio
import calendar
import hashlib
import json
import math
import re
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
import os
sys.path.insert(0, os.environ.get("ANDROMEDA_EVAL_BACKEND") or str(ROOT / "backend"))

CASES = Path(__file__).with_name("cases.jsonl")


def hash_embed(text: str, dim: int = 256) -> list[float]:
    t = unicodedata.normalize("NFKD", text.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    v = [0.0] * dim
    for w in re.findall(r"\w+", t):
        if len(w) < 3:
            continue
        w = w[:6]                                              # raíz tosca
        h = int(hashlib.md5(w.encode()).hexdigest(), 16)
        v[h % dim] += 1.0 if (h >> 8) & 1 else -1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def load_cases() -> list[dict]:
    return [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines() if line.strip()]


def stamp(as_of: str, days_ago: float) -> str:
    base = calendar.timegm(time.strptime(as_of, "%Y-%m-%d")) - days_ago * 86400
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(base))


async def run_case(make_store, case: dict, mode: str, k: int) -> list[str]:
    """Devuelve los ids (locales del caso) devueltos por la búsqueda, en orden."""
    with tempfile.TemporaryDirectory() as td:
        store = make_store(Path(td) / "mem.db")
        if mode in ("text", "hash"):
            await _stub_embeddings(store, mode)
        # modo ollama: se deja el _embed real
        idmap = {}
        for m in case["memories"]:
            mid = await _insert(store, m["text"], stamp(case["as_of"], m["days_ago"]), case["as_of"])
            idmap[mid] = m["id"]
        res = await _search(store, case, k)
        return [idmap.get(r["id"], r["id"]) for r in res]


async def _stub_embeddings(store, mode: str) -> None:
    """Sustituye al modelo de embeddings (no hay Ollama en CI). Sirve a la API antigua y a la nueva."""
    async def _batch(texts, kind="document"):
        if mode == "text":
            return [None] * len(texts)
        from app.memory import embeddings as emb
        return [emb.normalize(hash_embed(t)) for t in texts]

    async def _old(text, kind="document"):
        return None if mode == "text" else hash_embed(text)
    if hasattr(store, "embed"):
        store.embed.embed_batch = _batch
    store._embed = _old


async def _insert(store, text: str, created_at: str, as_of: str) -> str:
    if hasattr(store, "add_fact"):                              # API nueva
        return await store.add_fact(text, created_at=created_at, source="eval")
    mid = await store.save(text)                                # API antigua: save() + fecha por SQL
    import sqlite3
    c = sqlite3.connect(store.db_path)
    with c:
        c.execute("UPDATE memories SET created_at=? WHERE id=?", (created_at, mid))
    c.close()
    return mid


async def _search(store, case, k):
    if hasattr(store, "recall"):
        return await store.recall(case["query"], k=k, now=calendar.timegm(time.strptime(case["as_of"], "%Y-%m-%d")))
    return await store.search(case["query"], k=k)


def score(case: dict, got: list[str]) -> bool:
    if case.get("abstain"):
        return not got
    exp = case["expect"]
    if case["skill"] == "actualizacion":
        stale = case.get("stale", [])
        pos = {g: i for i, g in enumerate(got)}
        return exp[0] in pos and all(s not in pos or pos[s] > pos[exp[0]] for s in stale)
    return all(e in got for e in exp)


async def main_async(mode: str, k: int, tag: str, url: str = "http://127.0.0.1:11434", embed_model: str | None = None) -> dict:
    from app.memory.store import SemanticMemoryStore
    ollama_url = url if mode == "ollama" else "http://127.0.0.1:1"          # en text/hash nunca se toca la red
    make = lambda p: SemanticMemoryStore(db_path=str(p), ollama_url=ollama_url, embed_model=embed_model)      # noqa: E731
    cases = load_cases()
    por_hab: dict[str, list[bool]] = {}
    fallos = []
    t0 = time.perf_counter()
    for c in cases:
        got = await run_case(make, c, mode, k)
        ok = score(c, got)
        por_hab.setdefault(c["skill"], []).append(ok)
        if not ok:
            fallos.append({"id": c["id"], "query": c["query"], "got": got, "expect": c["expect"]})
    out = {"tag": tag, "mode": mode, "k": k, "seconds": round(time.perf_counter() - t0, 2), "cases": len(cases),
           "per_skill": {h: round(sum(v) / len(v), 2) for h, v in por_hab.items()},
           "overall": round(sum(sum(v) for v in por_hab.values()) / len(cases), 3),
           "false_memory_rate": round(1 - sum(por_hab.get("abstencion", [True])) / max(len(por_hab.get("abstencion", [1])), 1), 2),
           "failures": fallos,
           "note": "modo text/hash = plomería y ranking léxico; NO mide calidad semántica real"
                   if mode != "ollama" else "modelo de embeddings real vía Ollama"}
    return out


def modelo_embeddings_ausente(url: str, embed_model: str | None, tags: list[str] | None = None) -> str | None:
    """Con --mode ollama, sin el modelo de embeddings el banco mediría la búsqueda por palabras y lo etiquetaría como «real».
    Devuelve el mensaje de error, o None si el modelo está instalado."""
    if tags is None:
        import httpx
        try:
            tags = [m.get("name", "") for m in httpx.get(f"{url}/api/tags", timeout=10).json().get("models", [])]
        except Exception as e:                                                   # noqa: BLE001
            return f"No se pudo consultar Ollama en {url}: {e}"
    from app.memory import embeddings as emb
    conocidos = {m.name for m in emb.PRIORITY}
    emb_inst = [t for t in tags if t.split(":")[0] in conocidos]
    if embed_model is None:                      # la app elige el primero instalado por prioridad
        return None if emb_inst else ("No hay ningún modelo de embeddings instalado en Ollama.\n"
                                      "Instala uno, p. ej.: ollama pull nomic-embed-text")
    base = embed_model.split(":")[0]
    if any(t == embed_model or t.split(":")[0] == base for t in tags):
        return None
    return (f"El modelo de embeddings «{embed_model}» no está instalado en Ollama; el resultado no mediría embeddings reales.\n"
            f"Instálalo con: ollama pull {embed_model}\nInstalados que parecen de embeddings: {', '.join(emb_inst) or 'ninguno'}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["text", "hash", "ollama"], default="hash")
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--tag", default="run")
    ap.add_argument("--url", default="http://127.0.0.1:11434")
    ap.add_argument("--embed-model", default=None)
    ap.add_argument("--sin-multiconsulta", action="store_true",
                    help="A/B: apaga la búsqueda por partes de las preguntas con varios hechos (MEM-MQ)")
    ap.add_argument("--sin-lexico", action="store_true", help="A/B: apaga los conceptos es/ca/en de la búsqueda (MEM-LEX)")
    ap.add_argument("--cases", default=None, help="otro archivo de casos (p. ej. eval/memory/cases_vocab.jsonl)")
    ap.add_argument("--semantic-min", type=float, default=None,
                    help="solo para calibrar: sustituye SEMANTIC_ONLY_MIN durante esta ejecución (no cambia el valor de la app)")
    a = ap.parse_args()
    if a.mode == "ollama":
        falta = modelo_embeddings_ausente(a.url, a.embed_model)
        if falta:
            print(falta, file=sys.stderr)
            raise SystemExit(2)
    if a.sin_multiconsulta:
        os.environ["ANDROMEDA_MEM_MULTIQUERY"] = "0"
        a.tag = f"{a.tag}-sinmq"
    if a.sin_lexico:
        os.environ["ANDROMEDA_MEM_LEXICON"] = "0"
        a.tag = f"{a.tag}-sinlex"
    if a.cases:
        global CASES
        CASES = Path(a.cases)
        a.tag = f"{a.tag}-{CASES.stem}"
    if a.semantic_min is not None:
        from app.memory import store as _st
        _st.SEMANTIC_ONLY_MIN = a.semantic_min
        a.tag = f"{a.tag}-sm{a.semantic_min:g}"
    out = asyncio.run(main_async(a.mode, a.k, a.tag, a.url, a.embed_model))
    dest = ROOT / "eval" / "results"
    dest.mkdir(exist_ok=True)
    (dest / f"memory-{a.tag}-{a.mode}.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "failures"}, ensure_ascii=False, indent=2))
    print(f"fallos: {len(out['failures'])} (detalle en eval/results/)")


if __name__ == "__main__":
    main()
