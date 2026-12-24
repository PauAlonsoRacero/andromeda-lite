"""Reproduce sin LLM los ejemplos que se entregan a los modelos."""
import json
from pathlib import Path

import pytest

from app.core.docgen import schemas
from app.core.docgen.render import RENDERERS
from app.core.docgen.validate import validate_output
from app.core.webgen import build
from app.core.webgen.spec import WEB_SPEC

SKILLS = Path(__file__).resolve().parents[1] / "config" / "skills"


@pytest.mark.parametrize("kind,schema", [
    ("docx", schemas.DOC_SPEC), ("xlsx", schemas.SHEET_SPEC),
    ("pptx", schemas.SLIDE_SPEC), ("pagina-web", WEB_SPEC),
])
def test_entrega_real(tmp_path, kind, schema):
    path = SKILLS / f"crear-{kind}" / "examples" / "entrega.json"
    spec = json.loads(path.read_text(encoding="utf-8"))
    assert not schemas.validate(spec, schema)
    if kind == "pagina-web":
        build.render(spec, tmp_path)
        assert not build.check(tmp_path, spec)
        assert spec["paginas"][0]["titulo"] in (tmp_path / "index.html").read_text(encoding="utf-8")
        return
    out = tmp_path / f"entrega.{kind}"
    RENDERERS[out.suffix](spec, out)
    assert not validate_output(out)
    if kind == "xlsx":
        import openpyxl
        sheet = openpyxl.load_workbook(out).active
        assert sheet["B4"].value == "=SUM(B2:B3)"
        assert sheet["B2"].value + sheet["B3"].value == 52
