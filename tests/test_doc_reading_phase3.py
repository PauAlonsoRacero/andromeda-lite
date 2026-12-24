"""Fase 3.4: lectura de documentos para el modelo (pptx nuevo; DATO, límites y PDF escaneado fijados con test)."""
import pytest

from app.agent.documents import DocumentSet, register_document_tools
from app.agent.permissions import wrap_external
from app.agent.registry import build_registry
from app.agent.tools import ToolContext
from app.core import doc_reader
from app.core.workspace import Workspace
from app.docspec.render import render
from app.docspec.schema import validate


def _pptx(tmp_path):
    spec = validate({"version": 1, "format": "pptx", "slides": [
        {"title": "Portada ñ", "subtitle": "Sub", "cover": True},
        {"title": "Datos", "bullets": ["uno", {"text": "dos", "items": ["dos-a"]}], "notes": "di esto"},
        {"title": "Tabla", "table": {"header": ["a", "b"], "rows": [["1", "2"]]}}]})
    p = tmp_path / "d.pptx"
    p.write_bytes(render(spec))
    return p


def test_pptx_reader_slides_notes_tables(tmp_path):
    r = doc_reader.read_document(_pptx(tmp_path))
    assert r["kind"] == "pptx" and len(r["pages"]) == 3
    t = r["pages"][1]["text"]
    assert "# Datos" in t and "- uno" in t and "  - dos-a" in t and "Notas: di esto" in t
    assert r["tables"] and r["tables"][0]["rows"][0] == ["a", "b"]
    assert "3 de 3 diapositivas" in doc_reader.describe(r)


def test_pptx_via_isolated_worker_and_corrupt(tmp_path):
    r = doc_reader.read_document_isolated(str(_pptx(tmp_path)))
    assert r["pages"][0]["text"].startswith("# Portada")
    bad = tmp_path / "x.pptx"
    bad.write_bytes(b"PK\x03\x04basura")
    with pytest.raises(doc_reader.DocError):
        doc_reader.read_document_isolated(str(bad))


def test_read_document_tool_is_external_data_and_paginated(tmp_path):
    reg = build_registry()
    t = reg.get("read_document")
    assert t.external and t.read_only                       # su resultado es DATO y contamina el turno
    ctx = ToolContext(workspace=Workspace(tmp_path))
    (tmp_path / "largo.md").write_text("palabra " * 5000, encoding="utf-8")
    reg.call("read_document", {"path": "largo.md"}, ctx, "agent")
    out = reg.call("leer_documento", {"archivo": "largo.md", "desde": 0}, ctx, "agent")
    assert "quedan" in out and "desde=" in out                # paginación explícita
    assert len(out) < 11_000
    assert wrap_external("x", "read_document") != "x"


def test_scanned_pdf_says_no_text(tmp_path):
    from reportlab.pdfgen import canvas
    p = tmp_path / "e.pdf"
    c = canvas.Canvas(str(p))
    for _ in range(3):
        c.showPage()
    c.save()
    r = doc_reader.read_document(p)
    assert any("escaneado" in w for w in r["warnings"])


def test_size_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(doc_reader, "MAX_BYTES", 10)
    (tmp_path / "a.txt").write_text("x" * 100)
    with pytest.raises(doc_reader.DocError, match="demasiado grande"):
        doc_reader.read_document(tmp_path / "a.txt")
