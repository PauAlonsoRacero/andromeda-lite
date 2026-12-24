"""index_rank.py — mapa del repositorio con ranking personalizado tipo PageRank y presupuesto de tokens que NUNCA se supera (IX-03).

Se genera a demanda desde el índice (index_store, IX-02): cada archivo es un nodo; las aristas son referencias resueltas (extraída/inferida)
de un archivo a otro (peso √n). Personalización (parámetros fijados a priori, NO ajustados con el banco; ver docs/adenda4/ix01-decision.md):
  · archivos abiertos/mencionados por la persona ×50;
  · archivos que DEFINEN un identificador mencionado (nombre exacto) ×10; con una palabra del nombre ×3; nombre del archivo mencionado ×10.
Sin dependencias (PageRank por iteración de potencias, orden determinista). Presupuesto: `tokens(text) = ceil(len/3)` (cota CONSERVADORA,
≥ la estimación habitual de len/4), así que el texto devuelto nunca excede `budget` con esa medida ni con la de caracteres/4.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict

from app.code.index_store import CodeIndex

DAMPING = 0.85
W_OPEN, W_EXACT, W_WORD, W_FILE = 50.0, 10.0, 3.0, 10.0
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_SPLIT = re.compile(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])")


def tokens(text: str) -> int:
    return -(-len(text) // 3)


def budget_from_context(num_ctx: int, frac: float = 0.08, lo: int = 256, hi: int = 4096) -> int:
    """Presupuesto del mapa según el contexto REAL del modelo (num_ctx efectivo): fracción acotada."""
    try:
        return max(lo, min(hi, int(int(num_ctx) * frac)))
    except (TypeError, ValueError):
        return 1024


def _words(name: str) -> set[str]:
    return {w.lower() for w in _SPLIT.findall(name.replace("_", " "))} | {w.lower() for w in name.split("_") if w}


def mentioned(query: str) -> list[str]:
    seen: list[str] = []
    for m in _WORD.finditer(query or ""):
        w = m.group(0)
        if w.lower() not in seen:
            seen.append(w.lower())
    return seen


def pagerank(nodes: list[str], edges: dict[tuple[str, str], float], pers: dict[str, float], iters: int = 60) -> dict[str, float]:
    n = len(nodes)
    if n == 0:
        return {}
    tot = sum(pers.get(x, 1.0) for x in nodes)
    p = {x: pers.get(x, 1.0) / tot for x in nodes}
    out_w: dict[str, float] = defaultdict(float)
    inc: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for (a, b), w in sorted(edges.items()):
        out_w[a] += w
        inc[b].append((a, w))
    r = dict(p)
    for _ in range(iters):
        dang = sum(r[x] for x in nodes if out_w[x] == 0)
        nr = {}
        for x in nodes:
            s = sum(r[a] * w / out_w[a] for a, w in inc.get(x, ()))
            nr[x] = (1 - DAMPING) * p[x] + DAMPING * (s + dang * p[x])
        delta = sum(abs(nr[x] - r[x]) for x in nodes)
        r = nr
        if delta < 1e-10:
            break
    return r


def rank_files(idx: CodeIndex, query: str = "", open_files: list[str] | None = None) -> tuple[dict[str, float], dict[str, float]]:
    """(puntuación PageRank por archivo, personalización usada)."""
    db = idx.db
    nodes = sorted(r[0] for r in db.execute("SELECT path FROM files WHERE status='ok'"))
    edges: dict[tuple[str, str], float] = {}
    cnt: dict[tuple[str, str], int] = defaultdict(int)
    for a, b, n in db.execute("SELECT path,tpath,COUNT(*) FROM refs WHERE tpath IS NOT NULL AND tpath!=path GROUP BY path,tpath"):
        cnt[(a, b)] += n
    for (a, b), n in cnt.items():
        edges[(a, b)] = math.sqrt(n)
    ment = mentioned(query)
    pers: dict[str, float] = {}
    if ment:
        ms = set(ment)
        for path, name in db.execute("SELECT path,name FROM symbols"):
            low = name.lower()
            if low in ms:
                pers[path] = max(pers.get(path, 1.0), W_EXACT)
            elif ms & _words(name):
                pers[path] = max(pers.get(path, 1.0), W_WORD)
        for path in nodes:
            stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
            if stem in ms or ms & _words(stem):
                pers[path] = max(pers.get(path, 1.0), W_FILE if stem in ms else W_WORD)
    for f in open_files or []:
        if f in set(nodes):
            pers[f] = W_OPEN
    return pagerank(nodes, edges, pers), pers


def tiers(idx: CodeIndex, query: str, open_files: list[str] | None, pers: dict[str, float]) -> dict[str, int]:
    """Nivel de relevancia explícita (0 = mejor): 0 = abierto o DEFINE un identificador mencionado (o su nombre de archivo se menciona);
    1 = LLAMA/REFERENCIA un identificador mencionado que existe como símbolo; 2 = resto (solo PageRank). Añadido tras ver el fallo del
    ranking puro en `dev` (A01, A05, X05): con cientos de archivos el PageRank de los núcleos tapa la personalización ×10."""
    t: dict[str, int] = {}
    for p, w in pers.items():
        if w >= W_EXACT:
            t[p] = 0
    for f in open_files or []:
        t[f] = 0
    ment = [m for m in mentioned(query)]
    if ment:
        definidos = {r[0].lower() for r in idx.db.execute("SELECT DISTINCT name FROM symbols") if r[0].lower() in set(ment)}
        for n in definidos:
            for (p,) in idx.db.execute("SELECT DISTINCT path FROM refs WHERE lower(name)=?", (n,)):
                t.setdefault(p, 1)
    return t


def build_map(idx: CodeIndex, query: str = "", open_files: list[str] | None = None, budget: int = 1024, per_file: int = 8) -> dict:
    """Mapa en texto: archivos por ranking, con sus símbolos más relevantes (menciones primero, luego los más referenciados).
    Devuelve {text, tokens, budget, files, truncated, n_files_total}. `tokens <= budget` SIEMPRE."""
    budget = max(32, int(budget))
    rank, pers = rank_files(idx, query, open_files)
    tier = tiers(idx, query, open_files, pers)
    ment = set(mentioned(query))
    ref_in: dict[tuple[str, str], int] = defaultdict(int)
    for tp, tq, n in idx.db.execute("SELECT tpath,tqual,COUNT(*) FROM refs WHERE tpath IS NOT NULL AND tqual IS NOT NULL GROUP BY tpath,tqual"):
        ref_in[(tp, tq)] = n
    syms: dict[str, list] = defaultdict(list)
    for r in idx.db.execute("SELECT path,name,qual,kind,line,sig,parent FROM symbols ORDER BY path,line"):
        syms[r["path"]].append(r)
    orden = sorted(rank, key=lambda p: (tier.get(p, 2), -rank[p], p))
    max_chars = budget * 3
    partes: list[str] = []
    usados = 0
    files: list[str] = []
    truncado = False
    for p in orden:
        ss = syms.get(p, [])
        if not ss:
            continue
        cab = f"{p}:\n"
        if usados + len(cab) > max_chars:
            truncado = True
            break

        def prio(s) -> tuple:
            m = 0 if (s["name"].lower() in ment or ment & _words(s["name"])) else 1
            kind_pen = 1 if s["kind"] == "variable" and not (m == 0 or s["name"].isupper()) else 0
            return (kind_pen, m, -ref_in.get((p, s["qual"]), 0), s["line"])
        elegidos = sorted(sorted(ss, key=prio)[:per_file], key=lambda s: s["line"])
        lineas = []
        for s in elegidos:
            sg = " ".join(s["sig"].split())[:100]
            lineas.append(f"  {s['line']}: {'  ' if s['parent'] else ''}{sg}\n")
        bloque = cab
        anadido = False
        for ln in lineas:
            if usados + len(bloque) + len(ln) > max_chars:
                truncado = True
                break
            bloque += ln
            anadido = True
        if anadido:
            partes.append(bloque)
            usados += len(bloque)
            files.append(p)
        if truncado:
            break
    texto = "".join(partes)
    usados_tokens = tokens(texto)
    if usados_tokens > budget:
        raise ValueError("el mapa superó el presupuesto")
    return {"text": texto, "tokens": usados_tokens, "budget": budget, "files": files, "truncated": truncado or len(files) < len(orden),
            "n_files_total": len(orden), "personalized": bool(pers)}
