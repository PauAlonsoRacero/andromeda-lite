"""documents.py — conjunto de documentos de la conversación y sus tres modos de recuperación (§4.24-3).

  completo  el documento entero al prompt: solo si cabe en ≤ 30 % del num_ctx medido (umbral de diseño mío, a calibrar)
  enfocado  trozos recuperados con BM25 (el híbrido con embeddings + RRF llega con §4.17)
  agéntico  tres herramientas de solo lectura: buscar_en_documentos (5), grep_en_documentos (50),
            leer_documento (10.000 caracteres por lectura, tope 100.000); solo con modelos de herramientas fiables.
Cada resultado cita «archivo · página». Los documentos son DATO NO CONFIABLE (se envuelven como contenido externo).
"""
from __future__ import annotations

import re
from collections.abc import Callable

from app.security.external_content import wrap_external
from app.execution.tools import Tool, ToolContext, ToolError, ToolRegistry, _obj, _str
from app.core.doc_reader import DocError, describe, read_document_isolated

FULL_CONTEXT_FRACTION = 0.30
SEARCH_RESULTS = 5
GREP_MAX = 50
READ_CHUNK = 10_000
TOOL_CHUNK = 7_000          # lo que devuelve la herramienta por llamada: debajo de MAX_RESULT_CHARS (8.000) para no perder el aviso de continuación
READ_MAX = 100_000
CHUNK_CHARS = 1500


class DocumentSet:
    def __init__(self) -> None:
        self.docs: dict[str, dict] = {}

    def add(self, res: dict) -> None:
        self.docs[res["name"]] = res

    def names(self) -> list[str]:
        return list(self.docs)

    def _pages(self):
        for name, d in self.docs.items():
            for pg in d["pages"]:
                yield name, pg.get("n", 1), pg.get("name"), pg["text"]

    def total_chars(self) -> int:
        return sum(len(t) for _, _, _, t in self._pages())

    def full_text(self) -> str:
        partes = []
        for name, n, hoja, t in self._pages():
            etiqueta = f"{name} · {'hoja ' + hoja if hoja else 'p. ' + str(n)}"
            partes.append(f"[{etiqueta}]\n{t}")
        return "\n\n".join(partes)

    def search(self, query: str, k: int = SEARCH_RESULTS) -> list[dict]:
        from app.rag.bm25 import BM25Index
        from pathlib import Path
        idx = BM25Index(Path("unused.json"), persist=False)
        for name, n, hoja, t in self._pages():
            for i in range(0, max(len(t), 1), CHUNK_CHARS):
                trozo = t[i:i + CHUNK_CHARS]
                if trozo.strip():
                    idx.add_document(f"{name}\x00{n}\x00{hoja or ''}\x00{i}", trozo)
        out = []
        for r in idx.query(query, k=k):
            name, n, hoja, _ = r["doc_id"].split("\x00")
            out.append({"file": name, "page": int(n), "sheet": hoja or None, "text": r["text"], "score": r["score"]})
        return out

    def grep(self, pattern: str, limit: int = GREP_MAX) -> list[dict]:
        from app.agent.regex_guard import MAX_LINE, check_pattern
        if (motivo := check_pattern(str(pattern))):           # auditoría 3-dic #1: ReDoS
            raise ToolError(motivo if motivo.startswith("patrón") else f"patrón inválido: {motivo}")
        try:
            rx = re.compile(pattern, re.I)
        except re.error as e:
            raise ToolError(f"patrón inválido: {e}") from e
        out = []
        for name, n, hoja, t in self._pages():
            for ln, line in enumerate(t.splitlines(), 1):
                if rx.search(line[:MAX_LINE]):
                    out.append({"file": name, "page": n, "sheet": hoja or None, "line": ln, "text": line[:300]})
                    if len(out) >= limit:
                        return out
        return out

    def read(self, name: str, start: int = 0, end: int | None = None) -> dict:
        d = self.docs.get(name)
        if d is None:
            raise ToolError(f"documento desconocido: {name!r} (disponibles: {', '.join(self.docs) or 'ninguno'})")
        full = "\n\n".join(p["text"] for p in d["pages"])
        start = max(0, int(start))
        end = min(len(full), int(end) if end is not None else start + READ_CHUNK, start + READ_CHUNK, READ_MAX)
        if start >= len(full):
            raise ToolError(f"«desde» fuera de rango (el documento tiene {len(full)} caracteres)")
        return {"file": name, "from": start, "to": end, "total": len(full), "text": full[start:end],
                "more": end < len(full)}


def choose_recovery_mode(doc_tokens: int, num_ctx: int, tool_reliable: bool) -> str:
    if doc_tokens <= num_ctx * FULL_CONTEXT_FRACTION:
        return "full"
    return "agentic" if tool_reliable else "focused"


def full_context_block(ds: DocumentSet) -> str:
    return wrap_external(ds.full_text(), "documentos adjuntos")


def focused_context_block(ds: DocumentSet, query: str, k: int = SEARCH_RESULTS) -> str:
    rs = ds.search(query, k)
    if not rs:
        return ""
    cuerpo = "\n\n".join(f"[{r['file']} · {'hoja ' + r['sheet'] if r['sheet'] else 'p. ' + str(r['page'])}]\n{r['text']}" for r in rs)
    return wrap_external(cuerpo, "documentos adjuntos")


def _ds(ctx: ToolContext) -> DocumentSet:
    ds = ctx.extra.get("documents")
    if ds is None:
        ds = ctx.extra["documents"] = DocumentSet()
    return ds


def _cite(r: dict) -> str:
    return f"{r['file']} · {'hoja ' + r['sheet'] if r.get('sheet') else 'p. ' + str(r['page'])}"


def _t_search(ctx: ToolContext, a: dict) -> str:
    rs = _ds(ctx).search(a["consulta"])
    return "\n\n".join(f"[{_cite(r)}]\n{r['text'][:800]}" for r in rs) or "(sin coincidencias)"


def _t_grep(ctx: ToolContext, a: dict) -> str:
    rs = _ds(ctx).grep(a["patron"])
    return "\n".join(f"[{_cite(r)} · línea {r['line']}] {r['text']}" for r in rs) or "(sin coincidencias)"


def _t_read(ctx: ToolContext, a: dict) -> str:
    desde = int(a.get("desde") or 0)
    hasta = min(int(a["hasta"]) if a.get("hasta") is not None else desde + TOOL_CHUNK, desde + TOOL_CHUNK)   # que quepa en el tope de resultado y conserve el aviso «quedan»
    r = _ds(ctx).read(a["archivo"], desde, hasta)
    pie = f"\n… quedan {r['total'] - r['to']} caracteres (usa desde={r['to']})" if r["more"] else ""
    return f"[{r['file']} · caracteres {r['from']}–{r['to']} de {r['total']}]\n{r['text']}{pie}"


def make_reader_tool(reader: Callable[[str], dict] | None = None) -> Tool:
    """read_document(path): lee un PDF/Word/Excel del espacio de trabajo con el lector aislado y lo añade al conjunto."""
    def handler(ctx: ToolContext, a: dict) -> str:
        from app.core.workspace import _resolve_inside
        p = _resolve_inside(ctx.workspace.root, a["path"])
        try:
            res = (reader or read_document_isolated)(str(p))
        except DocError as e:
            raise ToolError(str(e)) from e
        _ds(ctx).add(res)
        return describe(res) + f". Usa buscar_en_documentos / grep_en_documentos / leer_documento sobre «{res['name']}»."
    return Tool("read_document", "Lee un PDF, Word, Excel, PowerPoint, CSV o texto del espacio de trabajo y lo deja disponible para buscar.",
                _obj({"path": _str("Ruta del documento")}, ["path"]), handler, read_only=True, category="documents", external=True)


def register_document_tools(reg: ToolRegistry, reader: Callable[[str], dict] | None = None) -> None:
    reg.register(make_reader_tool(reader))
    reg.register(Tool("buscar_en_documentos", "Busca por relevancia en los documentos leídos (5 resultados con archivo y página).",
                      _obj({"consulta": _str("Qué buscar")}, ["consulta"]), _t_search, read_only=True,
                      category="documents", external=True))
    reg.register(Tool("grep_en_documentos", "Busca un patrón (regex) en los documentos leídos; hasta 50 coincidencias.",
                      _obj({"patron": _str("Expresión regular")}, ["patron"]), _t_grep, read_only=True,
                      category="documents", external=True))
    reg.register(Tool("leer_documento", "Lee un tramo de un documento leído (máx. 7.000 caracteres por llamada; el aviso final dice desde dónde seguir).",
                      _obj({"archivo": _str("Nombre del documento"), "desde": {"type": "integer"}, "hasta": {"type": "integer"}},
                           ["archivo"]), _t_read, read_only=True, category="documents", external=True))
