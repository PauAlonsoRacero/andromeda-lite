"""core/m12_rag.py — Maestro 12, RAG, ingesta y memoria (AND-219, 214, 221, 222, 224, 227, 202, 209, 225, 226, 239, 206, 203, 204).
Solo stdlib. Piezas puras con dependencias inyectables (embeddings, LLM, sandbox); el cableado a la UI y al agente queda pendiente."""
from __future__ import annotations

import ast
import json
import re
import time
from dataclasses import dataclass, field


# ── AND-219: sonda de salud del índice ──────────────────────────────────────────────────────────────
class IndexHealth:
    def __init__(self, vectors: dict, search_by_vector, repair, sample: int = 20, top: int = 3):
        self.vectors, self.search, self.repair, self.sample, self.top, self.state = vectors, search_by_vector, repair, sample, top, "listo"

    def probe(self) -> dict:
        ids = sorted(self.vectors)[: self.sample]
        bad = [i for i in ids if self.vectors.get(i) is None or i not in [r for r in self.search(self.vectors[i], self.top)]]
        self.state = "error" if (bad and not ids) else ("reparando" if bad else "listo")
        return {"state": self.state, "checked": len(ids), "bad": bad, "chunks": len(self.vectors)}

    def heal(self) -> dict:
        r = self.probe()
        if r["state"] == "reparando":
            self.repair(r["bad"])
            r = self.probe()
        return r

    def http_status(self) -> int:
        return 503 if self.state != "listo" else 200


# ── AND-214: comprobaciones previas de ingesta ──────────────────────────────────────────────────────
def pdf_has_text_layer(page_texts: list[str], first: int = 5, min_chars: int = 40) -> bool:
    return sum(len(t.strip()) for t in page_texts[:first]) >= min_chars


def precheck(kind: str, page_texts: list[str] | None, size_bytes: int, *, tok_per_s: float = 400.0) -> dict:
    if kind == "pdf" and page_texts is not None and not pdf_has_text_layer(page_texts):
        return {"ok": False, "reason": "PDF sin capa de texto: necesita OCR", "extractor": None}
    extractor = {"pdf": "texto", "md": "prosa", "txt": "prosa", "py": "técnico", "js": "técnico"}.get(kind, "prosa")
    tokens = size_bytes // 4
    return {"ok": True, "extractor": extractor, "est_tokens": tokens, "est_seconds": round(tokens / tok_per_s, 1)}


def list_extractors(available: dict[str, bool]) -> list[str]:
    return sorted(k for k, v in available.items() if v)


# ── AND-221 / 222: estrategias de troceado y enriquecimiento ────────────────────────────────────────
def chunk_fixed(text: str, size: int, overlap_frac: float = 0.125) -> list[str]:
    step = max(1, int(size * (1 - overlap_frac)))
    return [text[i:i + size] for i in range(0, max(1, len(text)), step) if text[i:i + size].strip()]


def chunk_table(text: str, rows: int = 3) -> list[str]:
    lines = [l for l in text.splitlines() if l.strip()]
    if len(lines) < 3 or not lines[0].lstrip().startswith("|"):
        return [text]
    head, body = lines[:2], lines[2:]
    return ["\n".join(head + body[i:i + rows]) for i in range(0, len(body), rows)]


def compare_strategies(corpus: dict[str, str], strategies: dict, bench) -> list[dict]:
    """strategies: nombre → fn(text)->[chunks]; bench(chunks_by_doc)->{'mrr','recall'}. Ordenado por relevancia media."""
    rows = []
    for name, fn in strategies.items():
        r = bench({d: fn(t) for d, t in corpus.items()})
        rows.append({"strategy": name, **r, "score": (r["mrr"] + r["recall"]) / 2})
    return sorted(rows, key=lambda r: -r["score"])


def enrich_with_headings(chunk: str, headings: list[str]) -> dict:
    """Primero sin LLM: antepone la ruta de encabezados al texto indexado; el original se muestra."""
    return {"indexed": (" > ".join(headings) + "\n" if headings else "") + chunk, "display": chunk}


def keep_enrichment(recall_base: float, recall_enriched: float) -> bool:
    return recall_enriched > recall_base


# ── AND-224: auto-consulta con filtros ─────────────────────────────────────────────────────────────
def validate_filter(proposed: dict, schema: dict[str, set]) -> dict:
    """schema: campo → valores conocidos. Se descartan campos y valores inventados; varios valores → OR."""
    out = {}
    for k, v in (proposed or {}).items():
        vals = [x for x in (v if isinstance(v, list) else [v]) if k in schema and x in schema[k]]
        if vals:
            out[k] = vals
    return out


def filtered_search(search, query: str, flt: dict):
    r = search(query, flt)
    return (r, flt) if r or not flt else (search(query, {}), {})


# ── AND-227: respuestas con fundamento ──────────────────────────────────────────────────────────────
def validate_grounding(block: dict | None, retrieved_ids: set[str]) -> dict:
    if not block or not block.get("fragments"):
        return {"ok": True, "grounded": False, "note": "sin respaldo"}
    bad = [f["id"] for f in block["fragments"] if f["id"] not in retrieved_ids]
    return {"ok": not bad, "grounded": not bad, "rejected": bad}


# ── AND-202: índice en árbol para documentos largos ───────────────────────────────────────────────
def build_tree(pages: list[str]) -> list[dict]:
    """Estructura SIN modelo: encabezados Markdown/numerados → nodos con rango de páginas. Resumen: lo añade un modelo aparte."""
    heads = []
    for i, t in enumerate(pages, 1):
        for m in re.finditer(r"^(#{1,3}|\d+(?:\.\d+)*\.?)\s+(.+)$", t, re.M):
            heads.append({"title": m.group(2).strip(), "start": i})
    for a, b in zip(heads, heads[1:] + [{"start": len(pages)}], strict=True):
        a["end"] = max(a["start"], b["start"] if b is not heads[-1] or "title" in b else len(pages))
    if heads:
        heads[-1]["end"] = len(pages)
    return heads


def read_pages(pages: list[str], start: int, end: int) -> dict:
    return {"doc_pages": f"{start}-{end}", "text": "\n".join(pages[start - 1:end]), "cite": [{"page": p} for p in range(start, end + 1)]}


# ── AND-209: edición de fragmentos con historial y reversión ──────────────────────────────────────
class ChunkStore:
    def __init__(self, chunks: dict[str, str]):
        self.cur, self.hist = dict(chunks), {k: [] for k in chunks}

    def edit(self, cid: str, text: str, who: str = "usuario") -> dict:
        self.hist[cid].append({"old": self.cur[cid], "new": text, "who": who, "at": time.time()})
        self.cur[cid] = text
        return {"origin": "editado por el usuario", "reindex": [cid]}

    def revert(self, cid: str) -> bool:
        if not self.hist[cid]:
            return False
        self.cur[cid] = self.hist[cid].pop()["old"]
        return True


# ── AND-225: cita con página y posición ──────────────────────────────────────────────────────────────
def citation(doc: str, page: int | None, heading: str = "", bbox=None) -> dict:
    if page is None:
        return {"doc": doc, "page": None, "note": "sin procedencia de página: se muestra el texto"}
    return {"doc": doc, "page": page, "heading": heading, "bbox": bbox, "open_page": True}


# ── AND-226: agregación con código en sandbox (solo lectura, sin red) ──────────────────────────────
_FORBIDDEN = re.compile(r"\b(import|open|exec|eval|__\w+__|os|sys|subprocess|socket)\b")
_ATTR_PROHIBIDOS = {"format", "format_map", "mro", "gi_frame", "cr_frame", "f_globals", "f_locals", "f_back"}


def _ast_seguro(code: str) -> None:
    """La lista negra por regex se salta con texto construido en ejecución ("{0._"+"_class__}".format(x)): se valida también el AST."""
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as e:
        raise PermissionError(f"código no válido: {e.msg}") from e
    for n in ast.walk(tree):
        if isinstance(n, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.AsyncFunctionDef, ast.Await, ast.ClassDef)):
            raise PermissionError("código no permitido en el sandbox de agregación")
        if isinstance(n, ast.Attribute) and (n.attr.startswith("_") or n.attr in _ATTR_PROHIBIDOS):
            raise PermissionError("atributo no permitido en el sandbox de agregación")
        if isinstance(n, ast.While) or (isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Pow, ast.LShift))):
            raise PermissionError("bucle/potencia no permitido en el sandbox de agregación")   # AUD-S: DoS (10**10**10)
        if isinstance(n, ast.Name) and n.id.startswith("_"):
            raise PermissionError("nombre no permitido en el sandbox de agregación")


def run_aggregation(code: str, docs: dict[str, str]) -> dict:
    if _FORBIDDEN.search(code):
        raise PermissionError("código no permitido en el sandbox de agregación")
    _ast_seguro(code)
    env = {"__builtins__": {"len": len, "sum": sum, "min": min, "max": max, "sorted": sorted, "range": range, "int": int, "str": str, "any": any, "all": all}}
    loc = {"docs": dict(docs)}
    exec(code, env, loc)                                       # noqa: S102  # nosec B102 — builtins mínimos; el sandbox real (AND-70) es obligatorio en producción
    return {"result": loc.get("result"), "cites": sorted(docs)}


# ── AND-239: extracción tipada con referencias ─────────────────────────────────────────────────────
TYPES = {"text": str, "number": (int, float), "date": str, "bool": bool, "label": str, "rating": (int, float), "json": (dict, list)}


def validate_concepts(items: list[dict], n_paragraphs: int) -> dict:
    ok, bad = [], []
    for it in items:
        t, v = it.get("type"), it.get("value")
        valid = t in TYPES and isinstance(v, TYPES[t]) and not (t != "bool" and isinstance(v, bool) and t == "number") \
            and isinstance(it.get("page"), int) and isinstance(it.get("paragraph"), int) and 0 <= it["paragraph"] < n_paragraphs
        (ok if valid else bad).append(it)
    return {"items": ok, "rejected": bad}


def table_rows_with_header(header: list[str], rows: list[list[str]]) -> list[dict]:
    return [dict(zip(header, r, strict=False)) for r in rows]


# ── AND-206: aclaración y subconsultas ───────────────────────────────────────────────────────────────
_DEICTIC = re.compile(r"^\s*(eso|esto|aquello|lo|la|el mismo|ese|esa|¿?cómo lo|y eso)\b", re.I)


def needs_clarification(query: str, summary: str) -> bool:
    return bool(_DEICTIC.search(query)) and not summary.strip()


def split_questions(query: str, maximum: int = 3) -> list[str]:
    parts = [p.strip() for p in re.split(r"\?\s*|\s+y además\s+|;\s*", query) if len(p.strip()) > 8]
    return [p + "?" for p in parts[:maximum]] if len(parts) > 1 else [query]


# ── AND-203 / 204: memoria sin LLM y formato de intercambio ───────────────────────────────────────────
class Memory:
    def __init__(self):
        self.items, self.pending = [], []

    def save(self, text: str, source: str) -> dict:
        it = {"id": len(self.items) + 1, "text": text, "source": source, "entities": None, "scope": "global", "valid": True, "confidence": 1.0}
        self.items.append(it)
        self.pending.append(it["id"])
        return it

    def recall(self, q: str) -> list[dict]:
        ws = {w for w in re.findall(r"\w+", q.lower()) if len(w) > 2}
        return [i for i in self.items if ws & set(re.findall(r"\w+", i["text"].lower()))]

    def complete(self, extractor) -> int:
        n = 0
        for i in list(self.pending):
            it = self.items[i - 1]
            if it["entities"] is None:
                it["entities"] = extractor(it["text"]); n += 1
            self.pending.remove(i)
        return n

    def mode(self, llm_available: bool) -> str:
        return "completo" if llm_available else "sin LLM (guardado y búsqueda; extracción pendiente)"


def export_jsonl(items: list[dict]) -> str:
    return "\n".join(json.dumps({"v": 1, **{k: i.get(k) for k in ("text", "source", "valid", "scope", "confidence")}}, ensure_ascii=False) for i in items)


def import_jsonl(blob: str) -> dict:
    ok, quarantine = [], []
    for ln in blob.splitlines():
        try:
            d = json.loads(ln)
        except ValueError:
            quarantine.append({"raw": ln, "why": "JSON inválido"}); continue
        (ok if d.get("source") and d.get("v") == 1 and d.get("text") else quarantine).append(d if d.get("source") else {**d, "why": "sin procedencia"})
    return {"accepted": ok, "quarantine": quarantine}
