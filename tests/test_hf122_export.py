"""1.2 · regresiones de exportación que se vieron abriendo los archivos."""
from __future__ import annotations

import io

import pytest

from app.artifacts.store import ArtifactStore


@pytest.fixture
def s(tmp_path):
    return ArtifactStore(tmp_path / "a")


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader
    return "".join("".join(p.extract_text() for p in PdfReader(io.BytesIO(data), strict=True).pages).split())


@pytest.mark.parametrize("kind", ["docs", "slides"])
def test_pdf_conserva_los_simbolos_y_avisa_de_los_emojis(s, kind):
    from app.artifacts import export_fidelity
    txt = "Año ≥ 5 → 10 € ✓ łódź Ωμέγα Привет 😀 fin"
    cont = {"title": "t", "blocks": [{"type": "paragraph", "text": txt}]} if kind == "docs" else {"title": "t", "slides": [{"layout": "bullets", "title": "T", "bullets": [txt]}]}
    a = s.create(kind, "t", cont)
    data, *_ = s.export(a["id"], "pdf")
    rep = export_fidelity.take_report()
    t = _pdf(data)
    for x in ("Año", "≥", "→", "€", "łódź", "Ωμέγα", "Привет", "fin"):
        assert x in t, x
    assert rep and rep["warnings"]


def test_pptx_las_categorias_no_tapan_las_barras_negativas(s):
    from pptx import Presentation
    from pptx.enum.chart import XL_TICK_LABEL_POSITION
    a = s.create("slides", "t", {"title": "t", "slides": [{"layout": "chart", "title": "D", "chart": {"kind": "bar", "categories": ["x", "y"], "series": [{"name": "s", "values": [3, -2]}]}}]})
    p = Presentation(io.BytesIO(s.export(a["id"], "pptx")[0]))
    ch = next(sh.chart for sh in p.slides[0].shapes if sh.has_chart)
    assert ch.category_axis.tick_label_position == XL_TICK_LABEL_POSITION.LOW


def test_parche_en_texto_con_adornos(s):
    from app.artifacts.tools import prepare_editor_patch
    ok, err = prepare_editor_patch({"id": "x", "base_revision": 1, "ops": '```json\n[{"op":"set","path":"/title","value":"T"},]\n```'}, kind="docs")
    assert not err and ok["ops"] == [{"op": "set", "path": "/title", "value": "T"}]
    assert prepare_editor_patch({"id": "x", "base_revision": 1, "ops": '[{"op":"set","path":"/title","value":"T'}, kind="docs")[1]
