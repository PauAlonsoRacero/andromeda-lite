"""core/retrieval_bench.py — banco propio de recuperación (Maestro 12 · AND-220).

Pares (consulta, fuente esperada) con MRR@k y Recall@k. El núcleo DEBE venir de consultas reales (`load_pairs_jsonl`: registros
{"query", "source"}); se amplía con consultas SINTÉTICAS del corpus, deterministas (semilla fija) y de cuatro tipos:
directas, con razonamiento (dos pasajes del mismo documento), parciales (pocas palabras) y sin respuesta (miden la ABSTENCIÓN:
no devolver nada es lo correcto). El informe separa siempre reales y sintéticas.

Sin LLM y sin red: las sintéticas se generan con plantillas y estadísticas del corpus. El juez de corrección factual es un
callable LOCAL inyectable (`validate_judge` lo contrasta con una muestra humana antes de fiarse); no hay juez por defecto, y
en particular no hay ninguno de API remota. Honestidad: las sintéticas son más fáciles que las reales; no sustituyen a los logs.

`search_fn(query) -> [(fuente, puntuación)]` ordenado; lista vacía = el sistema se abstiene.
"""
from __future__ import annotations

import json
import math
import random
import re
import statistics
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from app.core.bm25 import fold
from app.memory import ranking as rk

KINDS = ("real", "synthetic")
QTYPES = ("directa", "razonamiento", "parcial", "sin_respuesta")
DEFAULT_MIX = {"directa": 0.4, "razonamiento": 0.2, "parcial": 0.2, "sin_respuesta": 0.2}
MAX_DOCS = 200            # tope de documentos con los que se generan sintéticas
MAX_PAIRS = 400           # tope de sintéticas por generación

_REASON_PREFIX = {"es": "por qué razón", "ca": "per quina raó", "en": "why does it follow that"}
_NOANS_PREFIX = {"es": "cuál es el valor de", "ca": "quin és el valor de", "en": "what is the value of"}
_SENT = re.compile(r"(?<=[.!?])\s+|\n+")
_WORD = re.compile(r"[^\W\d_]{4,}", re.U)
_ABC = "bcdfghjklmnpqrstvwxz"
_VOW = "aeiou"


@dataclass(frozen=True)
class Pair:
    query: str
    source: str | None            # None = sin respuesta en el corpus
    kind: str = "real"            # real | synthetic
    qtype: str = "directa"
    lang: str = "es"
    reference: str = ""           # respuesta de referencia (opcional; habilita similitud y juez)

    def __post_init__(self):
        if self.kind not in KINDS or self.qtype not in QTYPES:
            raise ValueError(f"par inválido: kind={self.kind!r} qtype={self.qtype!r}")
        if (self.source is None) != (self.qtype == "sin_respuesta"):
            raise ValueError("source=None si y solo si qtype='sin_respuesta'")


# ── carga de reales ────────────────────────────────────────────────────────
def load_pairs_jsonl(path: str | Path, lang: str = "es") -> list[Pair]:
    """Núcleo real: una línea JSON por par ({"query","source","reference"?,"qtype"?}); source null = sin respuesta."""
    out = []
    for ln in Path(path).read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        d = json.loads(ln)
        src = d.get("source")
        out.append(Pair(d["query"], src, "real", "sin_respuesta" if src is None else d.get("qtype", "directa"),
                        d.get("lang", lang), d.get("reference", "")))
    return out


def dump_pairs_jsonl(pairs: Iterable[Pair], path: str | Path) -> None:
    Path(path).write_text("\n".join(json.dumps(asdict(p), ensure_ascii=False) for p in pairs) + "\n", encoding="utf-8")


# ── generación sintética ───────────────────────────────────────────────────
def _content_words(sentence: str) -> list[str]:
    """Palabras con contenido en su forma original (minúsculas): las que `ranking.content_terms` no descarta."""
    out, seen = [], set()
    for w in _WORD.findall(sentence.lower()):
        if w not in seen and rk.content_terms(w):
            seen.add(w)
            out.append(w)
    return out


def _sentences(text: str) -> list[str]:
    res = []
    for s in _SENT.split(text or ""):
        s = re.sub(r"^#+\s*", "", s.strip())
        if len(_content_words(s)) >= 4:
            res.append(s)
    return res


def _rare_first(words: list[str], df: Counter, n: int) -> list[str]:
    """Las `n` palabras más raras del corpus, conservando el orden de aparición (desempate estable)."""
    ranked = sorted(range(len(words)), key=lambda i: (df.get(fold(words[i]), 0), i))[:n]
    return [words[i] for i in sorted(ranked)]


def _pseudo_word(rng: random.Random, vocab: set[str]) -> str:
    while True:
        w = "".join(rng.choice(_ABC) + rng.choice(_VOW) for _ in range(rng.randint(3, 4))) + rng.choice(_ABC)
        if fold(w) not in vocab:
            return w


def _counts(mix: dict[str, float], total: int) -> dict[str, int]:
    pesos = {t: max(0.0, float(mix.get(t, 0.0))) for t in QTYPES}
    s = sum(pesos.values()) or 1.0
    cnt = {t: int(total * pesos[t] / s) for t in QTYPES}
    resto = total - sum(cnt.values())
    for t in sorted(QTYPES, key=lambda t: -pesos[t])[:max(0, resto)]:
        cnt[t] += 1
    return cnt


def generate_synthetic(corpus: dict[str, str], *, seed: int = 0, n: int = 40, lang: str = "es",
                       mix: dict[str, float] | None = None, max_docs: int = MAX_DOCS,
                       max_pairs: int = MAX_PAIRS) -> list[Pair]:
    """`n` pares sintéticos (tope `max_pairs`) con mezcla de tipos. Mismo corpus + semilla + parámetros → mismos pares."""
    n = max(0, min(int(n), max_pairs))
    rng = random.Random(seed)
    paths = sorted(corpus)
    if len(paths) > max_docs:
        paths = sorted(rng.sample(paths, max_docs))
    sents = {p: _sentences(corpus[p]) for p in paths}
    paths = [p for p in paths if sents[p]]
    if not paths or n == 0:
        return []
    df: Counter = Counter()
    for p in sorted(corpus):                                    # df sobre TODO el corpus: la rareza no depende del muestreo
        df.update({fold(w) for w in _WORD.findall(corpus[p].lower())})
    vocab = set(df)
    cnt = _counts(mix or DEFAULT_MIX, n)
    pre_r, pre_n = _REASON_PREFIX.get(lang, _REASON_PREFIX["en"]), _NOANS_PREFIX.get(lang, _NOANS_PREFIX["en"])
    out: list[Pair] = []
    for _ in range(cnt["directa"]):
        p = rng.choice(paths)
        s = rng.choice(sents[p])
        out.append(Pair(" ".join(_rare_first(_content_words(s), df, 6)), p, "synthetic", "directa", lang, s))
    for _ in range(cnt["parcial"]):
        p = rng.choice(paths)
        s = rng.choice(sents[p])
        out.append(Pair(" ".join(_rare_first(_content_words(s), df, 2)), p, "synthetic", "parcial", lang, s))
    for _ in range(cnt["razonamiento"]):
        p = rng.choice(paths)
        a, b = (rng.sample(sents[p], 2) if len(sents[p]) >= 2 else (sents[p][0], sents[p][0]))
        q = f"{pre_r} " + " ".join(_rare_first(_content_words(a), df, 3) + _rare_first(_content_words(b), df, 3))
        out.append(Pair(q, p, "synthetic", "razonamiento", lang, f"{a} {b}"))
    for _ in range(cnt["sin_respuesta"]):
        out.append(Pair(f"{pre_n} {_pseudo_word(rng, vocab)} {_pseudo_word(rng, vocab)}", None, "synthetic",
                        "sin_respuesta", lang))
    return out


# ── métricas ───────────────────────────────────────────────────────────────
def _docs(results: Sequence, k: int) -> list[str]:
    """Fuentes distintas en orden, hasta k (varios fragmentos del mismo documento cuentan una vez)."""
    seen, out = set(), []
    for r in results:
        src = r[0] if isinstance(r, (tuple, list)) else r
        if src not in seen:
            seen.add(src)
            out.append(src)
        if len(out) >= k:
            break
    return out


def reciprocal_rank(ranked: Sequence[str], source: str, k: int) -> float:
    for i, s in enumerate(ranked[:k]):
        if s == source:
            return 1.0 / (i + 1)
    return 0.0


def _agg(rows: list[tuple[float, bool]]) -> dict:
    n = len(rows)
    return {"n": n, "mrr_at_k": round(sum(r for r, _ in rows) / n, 4) if n else None,
            "recall_at_k": round(sum(1 for _, h in rows if h) / n, 4) if n else None}


def run_bench(search_fn: Callable[[str], list], pairs: Sequence[Pair], k: int = 5, *,
              min_score: float | None = None) -> dict:
    """Informe con reales y sintéticas SEPARADAS (y sintéticas por tipo). Las «sin respuesta» no entran en MRR/Recall:
    se miden con `abstention_rate` (no devolver nada, o nada por encima de `min_score` si se da)."""
    ans: dict[str, list] = {"real": [], "synthetic": []}
    ans_t: dict[str, list] = {t: [] for t in QTYPES if t != "sin_respuesta"}
    no_ans: dict[str, list[bool]] = {"real": [], "synthetic": []}
    for p in pairs:
        res = [r for r in (search_fn(p.query) or [])
               if min_score is None or not isinstance(r, (tuple, list)) or r[1] >= min_score]
        if p.source is None:
            no_ans[p.kind].append(not res)
            continue
        rr = reciprocal_rank(_docs(res, k), p.source, k)
        row = (rr, rr > 0)
        ans[p.kind].append(row)
        if p.kind == "synthetic":
            ans_t[p.qtype].append(row)

    def abst(xs):
        return {"n": len(xs), "abstention_rate": round(sum(xs) / len(xs), 4) if xs else None}
    return {"k": k, "real": {**_agg(ans["real"]), "sin_respuesta": abst(no_ans["real"])},
            "synthetic": {**_agg(ans["synthetic"]), "sin_respuesta": abst(no_ans["synthetic"]),
                          "por_tipo": {t: _agg(v) for t, v in ans_t.items()}},
            "nota": "reales y sintéticas se informan por separado; el núcleo debe venir de logs reales"}


def seed_spread(search_fn: Callable[[str], list], corpus: dict[str, str], seeds: Sequence[int], *, k: int = 5,
                n: int = 40, lang: str = "es", mix: dict[str, float] | None = None) -> dict:
    """MRR@k sintético con varias semillas: media, desviación y rango (el «ruido» entre semillas)."""
    vals = []
    for s in seeds:
        r = run_bench(search_fn, generate_synthetic(corpus, seed=s, n=n, lang=lang, mix=mix), k)
        if r["synthetic"]["mrr_at_k"] is not None:
            vals.append(r["synthetic"]["mrr_at_k"])
    if not vals:
        return {"seeds": list(seeds), "mean": None, "std": None, "range": None}
    return {"seeds": list(seeds), "values": vals, "mean": round(statistics.fmean(vals), 4),
            "std": round(statistics.pstdev(vals), 4), "range": round(max(vals) - min(vals), 4)}


# ── similitud y juez local ─────────────────────────────────────────────────
def similarity(a: str, b: str) -> float:
    """F1 de tokens (0..1) entre respuesta y referencia: local, sin modelo."""
    ta, tb = Counter(rk.content_terms(a)), Counter(rk.content_terms(b))
    inter = sum((ta & tb).values())
    if not inter:
        return 0.0
    p, r = inter / sum(ta.values()), inter / sum(tb.values())
    return 2 * p * r / (p + r)


def validate_judge(judge: Callable[[str, str, str], bool], sample: Sequence[tuple[str, str, str, bool]],
                   min_agreement: float = 0.8, min_n: int = 10) -> dict:
    """Contrasta un juez LOCAL (pregunta, respuesta, referencia → ¿correcta?) con una muestra etiquetada por una persona
    [(pregunta, respuesta, referencia, etiqueta_humana)]. `valid` exige acuerdo y muestra suficientes."""
    if not sample:
        return {"n": 0, "agreement": None, "kappa": None, "valid": False, "reason": "sin muestra humana"}
    pred = [bool(judge(q, a, r)) for q, a, r, _ in sample]
    hum = [bool(h) for *_, h in sample]
    n = len(sample)
    acu = sum(p == h for p, h in zip(pred, hum, strict=True)) / n
    pe = (sum(pred) / n) * (sum(hum) / n) + (1 - sum(pred) / n) * (1 - sum(hum) / n)
    kappa = 1.0 if math.isclose(pe, 1.0) else (acu - pe) / (1 - pe)
    ok = n >= min_n and acu >= min_agreement
    return {"n": n, "agreement": round(acu, 4), "kappa": round(kappa, 4), "valid": ok,
            "reason": "" if ok else f"muestra={n} (mín. {min_n}) o acuerdo<{min_agreement}"}


def answer_quality(pairs: Sequence[Pair], answer_fn: Callable[[str], str],
                   judge: Callable[[str, str, str], bool] | None = None, judge_validation: dict | None = None) -> dict:
    """Similitud con la referencia (si la hay) y, SOLO con un juez validado, corrección factual."""
    sims, correct = [], []
    usar_juez = judge is not None and bool(judge_validation and judge_validation.get("valid"))
    for p in pairs:
        if not p.reference:
            continue
        ans = answer_fn(p.query)
        sims.append(similarity(ans, p.reference))
        if usar_juez:
            correct.append(bool(judge(p.query, ans, p.reference)))
    return {"n": len(sims), "similarity": round(statistics.fmean(sims), 4) if sims else None,
            "factual_correctness": round(sum(correct) / len(correct), 4) if correct else None,
            "judge": "validado" if usar_juez else "no usado (sin juez local validado con muestra humana)"}
