"""core/rag_parent.py — indexación padre-hijo con herramienta de dos pasos (Maestro 12 · AND-205).

Padres por encabezados Markdown (se fusionan los pequeños y se parten los grandes: ~2.000–4.000 caracteres); hijos de ~500
caracteres con solape 100 (valores de ejemplo, no óptimos: ver `retrieval_bench`). Se busca sobre los hijos (BM25 con raíces,
y coseno si hay `embed_fn`, fusionados con RRF) con umbral, pero se devuelve el PADRE: id, archivo y extracto. La segunda
herramienta lee el padre completo. Marcadores: `[sin resultados]` y `[sin padre]`.

`TwoStepGuard`: el primer paso es SIEMPRE buscar; tope de 8 llamadas a herramienta y 10 iteraciones; no repite consultas ni
lee dos veces el mismo padre. `run_two_step` es un controlador independiente del bucle del agente (el modelo se inyecta).
No hay LLM ni red aquí.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from app.memory import project_rag as pr
from app.core.bm25 import fold
from app.memory import ranking as rk

PARENT_MIN, PARENT_MAX = 2000, 4000
CHILD_SIZE, CHILD_OVERLAP = 500, 100
MAX_CALLS, MAX_ITERS = 8, 10
MIN_BM25 = 0.5                      # como `rag_tool`: sin vectores, hace falta coincidencia léxica real
NO_RESULTS = "[sin resultados]"
NO_PARENT = "[sin padre]"
_HEAD = re.compile(r"^#{1,4}\s+\S")


@dataclass
class Parent:
    id: str
    path: str
    title: str
    text: str


@dataclass
class Child:
    parent_id: str
    text: str


def _sections(text: str) -> list[str]:
    secs, buf = [], []
    for ln in (text or "").splitlines():
        if _HEAD.match(ln) and buf:
            secs.append("\n".join(buf))
            buf = []
        buf.append(ln)
    if buf:
        secs.append("\n".join(buf))
    return [s for s in secs if s.strip()]


def _split_big(sec: str, limit: int) -> list[str]:
    """Parte una sección grande por párrafos; un párrafo mayor que `limit` se corta duro."""
    out, cur = [], ""
    for para in re.split(r"\n\s*\n", sec):
        while len(para) > limit:
            if cur:
                out.append(cur)
                cur = ""
            out.append(para[:limit])
            para = para[limit:]
        if cur and len(cur) + len(para) + 2 > limit:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n\n{para}" if cur else para
    if cur.strip():
        out.append(cur)
    return out


def split_parents(path: str, text: str, pmin: int = PARENT_MIN, pmax: int = PARENT_MAX) -> list[Parent]:
    piezas: list[str] = []
    for s in _sections(text):
        piezas.extend(_split_big(s, pmax) if len(s) > pmax else [s])
    fus: list[str] = []
    for p in piezas:                                   # fusiona pequeños con el anterior sin pasar de pmax
        if fus and (len(fus[-1]) < pmin) and len(fus[-1]) + len(p) + 2 <= pmax:
            fus[-1] = f"{fus[-1]}\n\n{p}"
        else:
            fus.append(p)
    if len(fus) > 1 and len(fus[-1]) < pmin and len(fus[-2]) + len(fus[-1]) + 2 <= pmax:
        fus[-2] = f"{fus[-2]}\n\n{fus.pop()}"          # cola pequeña: al anterior si cabe
    out = []
    for n, t in enumerate(fus):
        first = next((ln for ln in t.splitlines() if ln.strip()), "")
        pid = "p" + hashlib.sha1(f"{path}\n{n}\n{t[:80]}".encode(), usedforsecurity=False).hexdigest()[:8]
        out.append(Parent(pid, path, re.sub(r"^#+\s*", "", first)[:70], t))
    return out


def split_children(text: str, size: int = CHILD_SIZE, overlap: int = CHILD_OVERLAP) -> list[str]:
    text = (text or "").strip()
    if len(text) <= size:
        return [text] if text else []
    out, i = [], 0
    while i < len(text):
        j = min(len(text), i + size)
        if j < len(text):                              # no cortar a mitad de palabra si hay un espacio razonable cerca
            sp = text.rfind(" ", i + size // 2, j)
            j = sp if sp > i else j
        out.append(text[i:j].strip())
        if j >= len(text):
            break
        i = max(j - overlap, i + 1)
    return [c for c in out if c]


class ParentChildIndex:
    def __init__(self, corpus: dict[str, str] | None = None, *, embed_fn: Callable[[list[str]], list] | None = None,
                 pmin: int = PARENT_MIN, pmax: int = PARENT_MAX, csize: int = CHILD_SIZE, coverlap: int = CHILD_OVERLAP):
        self.embed_fn, self.pmin, self.pmax, self.csize, self.coverlap = embed_fn, pmin, pmax, csize, coverlap
        self.docs: dict[str, str] = dict(corpus or {})
        self._build()

    def _build(self) -> None:
        self.parents: dict[str, Parent] = {}
        self.children: list[Child] = []
        for path in sorted(self.docs):
            for p in split_parents(path, self.docs[path], self.pmin, self.pmax):
                self.parents[p.id] = p
                self.children += [Child(p.id, c) for c in split_children(p.text, self.csize, self.coverlap)]
        self._bm = rk.BM25([f"{self.parents[c.parent_id].path} {c.text}" for c in self.children]) if self.children else None
        self._vecs = self.embed_fn([c.text for c in self.children]) if (self.embed_fn and self.children) else None

    def add_document(self, path: str, text: str) -> None:
        self.docs[path] = text
        self._build()

    def remove_document(self, path: str) -> None:
        self.docs.pop(path, None)
        self._build()

    def search(self, query: str, k: int = 3, extract_chars: int = 240) -> list[dict]:
        """[{parent_id, path, titulo, score, extracto}] — un padre por resultado (varios hijos del mismo padre cuentan una vez).
        `score` es el BM25 crudo del mejor hijo (umbral estable entre consultas)."""
        if not self.children or self._bm is None:
            return []
        q = rk.content_terms(query or "")
        sc = self._bm.score(q) if q else [0.0] * len(self.children)
        lex = sorted(((i, s) for i, s in enumerate(sc) if s >= MIN_BM25), key=lambda x: -x[1])
        listas = [[i for i, _ in lex]]
        if self._vecs is not None and self.embed_fn is not None:
            try:
                qv = self.embed_fn([query])[0]
                cos = [(i, pr._cos(qv, v)) for i, v in enumerate(self._vecs)]
                listas.append([i for i, c in sorted(((i, c) for i, c in cos if c is not None and c >= pr.COSINE_MIN),
                                                    key=lambda x: -x[1])])
            except Exception:                                  # noqa: BLE001
                pass
        fus = rk.rrf([x for x in listas if x])
        out, vistos = [], set()
        for i in sorted(fus, key=lambda j: -fus[j]):
            ch = self.children[i]
            if ch.parent_id in vistos:
                continue
            vistos.add(ch.parent_id)
            p = self.parents[ch.parent_id]
            out.append({"parent_id": p.id, "path": p.path, "titulo": p.title, "score": round(dict(lex).get(i, 0.0), 3),
                        "extracto": ch.text[:extract_chars]})
            if len(out) >= max(1, min(int(k or 3), 10)):
                break
        return out

    def read_parent(self, pid: str, max_chars: int = 4000) -> str:
        p = self.parents.get(pid)
        return NO_PARENT if p is None else p.text[:max_chars]


@dataclass
class TwoStepGuard:
    max_calls: int = MAX_CALLS
    max_iters: int = MAX_ITERS
    calls: int = 0
    iters: int = 0
    searched: bool = False
    queries: set = field(default_factory=set)
    read: set = field(default_factory=set)

    def tick(self) -> str | None:
        """Cuenta una iteración del bucle; devuelve motivo si se agotó."""
        self.iters += 1
        return "tope de iteraciones" if self.iters > self.max_iters else None

    def check(self, tool: str, arg: str) -> str | None:
        """None si la llamada es válida; si no, el motivo (no cuenta como llamada ejecutada salvo el tope)."""
        if self.calls >= self.max_calls:
            return f"tope de {self.max_calls} llamadas"
        if tool == "read" and not self.searched:
            return "el primer paso es siempre buscar"
        if tool == "search" and " ".join(fold(arg).split()) in self.queries:
            return "consulta repetida"
        if tool == "read" and arg in self.read:
            return "padre ya leído"
        return None

    def commit(self, tool: str, arg: str) -> None:
        self.calls += 1
        if tool == "search":
            self.searched = True
            self.queries.add(" ".join(fold(arg).split()))
        else:
            self.read.add(arg)


FALLBACK = "No he podido responder con fiabilidad dentro del límite de búsquedas; esto es lo que se encontró: "


def run_two_step(question: str, step: Callable[[list[dict]], dict], index: ParentChildIndex, *,
                 guard: TwoStepGuard | None = None, k: int = 3) -> dict:
    """Controlador: `step(historial)` devuelve {"tool":"search","query":..} | {"tool":"read","id":..} | {"final":texto}.
    Devuelve {"answer", "history", "fallback": bool, "calls", "reads"}. Si se agotan los topes, respuesta de reserva."""
    g = guard or TwoStepGuard()
    hist: list[dict] = [{"role": "user", "content": question}]
    while True:
        if g.tick():
            break
        act = step(hist)
        if "final" in act:
            if not g.searched:                                 # primer paso siempre buscar: no se acepta responder a ciegas
                hist.append({"role": "tool", "content": "[error] el primer paso es siempre buscar"})
                continue
            return {"answer": act["final"], "history": hist, "fallback": False, "calls": g.calls, "reads": sorted(g.read)}
        tool = act.get("tool", "")
        arg = act.get("query" if tool == "search" else "id", "")
        why = g.check(tool, arg) if tool in ("search", "read") else "herramienta desconocida"
        if why:
            hist.append({"role": "tool", "content": f"[error] {why}"})
            if why.startswith("tope"):
                break
            continue
        g.commit(tool, arg)
        if tool == "search":
            hits = index.search(arg, k)
            hist.append({"role": "tool", "tool": "search", "hits": hits, "content": str(hits) if hits else NO_RESULTS})
        else:
            hist.append({"role": "tool", "tool": "read", "content": index.read_parent(arg)})
    vistos = [h["content"][:200] for h in hist if h.get("tool") == "read" and h["content"] != NO_PARENT]
    return {"answer": FALLBACK + (" | ".join(vistos) if vistos else "nada relevante."), "history": hist,
            "fallback": True, "calls": g.calls, "reads": sorted(g.read)}
