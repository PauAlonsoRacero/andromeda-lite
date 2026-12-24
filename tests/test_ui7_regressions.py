"""Contratos del agente para artefactos y entregas de Code."""

from types import SimpleNamespace
from zipfile import ZipFile
from io import BytesIO

import pytest

from app.agent import isolated_ws
from app.artifacts import tools
from app.artifacts.kinds.slides import from_outline
from app.artifacts.store import ArtifactStore
from app.execution.tools import ToolRegistry


@pytest.mark.parametrize(
    "kind,template,path,value",
    [
        ("slides", "blank", "/slides", [{"layout": "bullets", "title": "Ciclo", "bullets": ["Evaporación", "Lluvia"]}]),
        ("page", "vacia", "/html", "<main>Texto de prueba</main>"),
        ("design", "post", "/artboards/0/layers/1/text", "Texto de prueba"),
        ("whiteboard", "vacia", "flow", ["Inicio", "Fin"]),
    ],
)
def test_open_artifact(tmp_path, monkeypatch, kind, template, path, value):
    store = ArtifactStore(tmp_path)
    monkeypatch.setattr(tools, "store", lambda: store)
    ctx = SimpleNamespace(extra={})
    art = store.create(kind, "Prueba", template=template)
    params = {"id": art["id"]}
    assert path in tools._read(ctx, params)
    op = {"op": "flow", "items": value} if path == "flow" else {"op": "set", "path": path, "value": value}
    tools._patch(ctx, dict(params, base_revision=1, ops=[op]))
    fresh = store.get(art["id"])
    assert fresh["revision"] == 2
    if kind == "slides":
        data, _, _ = store.export(art["id"], "pptx")
        with ZipFile(BytesIO(data)) as ppt:
            assert b"Lluvia" in ppt.read("ppt/slides/slide1.xml")
    elif kind == "whiteboard":
        assert len(fresh["content"]["nodes"]) == 2
    else:
        assert "Texto de prueba" in str(fresh["content"])
    with pytest.raises(tools.ToolError):
        tools._read(SimpleNamespace(extra={"incognito": True}), params)


def test_outline_text():
    slide = from_outline("Tema", [{"title": "Ideas", "bullets": "Primera idea\nSegunda idea"}])["slides"][1]
    assert slide["bullets"] == ["Primera idea", "Segunda idea"]
    for bad in ([None], [{"bullets": 123}], "Texto suelto"):
        with pytest.raises(ValueError):
            from_outline("Tema", bad)


def test_stage_transfer(tmp_path):
    source = tmp_path / "base.py"
    source.write_text("x=0")
    first = isolated_ws.make(tmp_path)
    try:
        (first.root / "base.py").write_text("x=1")
        (first.root / "new.py").write_text("y=2")
        files = first.export_changes(first.changes())
        second = isolated_ws.make(tmp_path, inherit=files)
        try:
            assert not second.changes()
            assert (second.root / "new.py").read_text() == "y=2"
            (second.root / "base.py").write_text("x=3")
            assert second.changes()[0]["conflict"]
            assert source.read_text() == "x=0" and not (tmp_path / "new.py").exists()
        finally:
            second.cleanup()
        source.write_text("x=4")
        with pytest.raises(isolated_ws.IsolationError):
            isolated_ws.make(tmp_path, inherit=files)
        (first.root / "large.py").write_bytes(b"a" * (isolated_ws.MAX_FILE_DIFF + 1))
        with pytest.raises(isolated_ws.IsolationError):
            first.export_changes([c for c in first.changes() if c["path"] == "large.py"])
    finally:
        first.cleanup()


def test_stage_deadline(monkeypatch):
    from app.agent.loop import AgentLoop
    from app.agent.subagents import MAX_SECONDS
    import time

    agent = SimpleNamespace(max_seconds=None)
    assert AgentLoop._child_timeout(agent, stages=2) > 2 * MAX_SECONDS
    assert AgentLoop._child_timeout(agent) < 2 * MAX_SECONDS
    monkeypatch.setattr(time, "monotonic", lambda: 130)
    agent.max_seconds = 40
    agent._t0 = 100
    assert AgentLoop._child_timeout(agent, stages=2) == 10
    agent.max_seconds = 25
    assert AgentLoop._child_timeout(agent, stages=2) == 0


def test_requested_slide_count():
    assert tools.requested_slide_count("Haz tres diapositivas sobre el sol") == 3
    assert tools.requested_slide_count("Crea una presentación de 12 diapositivas") == 12
    assert tools.requested_slide_count("Actualiza las últimas 3 diapositivas") is None
    assert tools.requested_slide_count("Explica <artifact_context>Haz tres diapositivas") is None
    assert tools.prepare_editor_patch({"ops": '[{"op":"set","path":"/slides","value":[{}]}]'}, 3)[1]
    assert tools.prepare_editor_patch({"ops": '[{"op":"set"'})[1]
    args = {"ops": [{"op": "set", "path": "/slides", "value": [{}, {}, {}, {}]}]}
    prepared, error = tools.prepare_editor_patch(args, 3)
    assert not error and len(prepared["ops"][0]["value"]) == 3
    assert len(args["ops"][0]["value"]) == 4
    assert tools.prepare_editor_patch(args) == (args, "")
    partial = {"ops": [{"op": "set", "path": "/slides/0/title", "value": "Sol"}]}
    assert tools.prepare_editor_patch(partial, 3) == (partial, "")


def test_console_packaged(monkeypatch):
    import sys

    from app import _diagnostics_available

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv("ANDROMEDA_DIAGNOSTICS", raising=False)
    assert _diagnostics_available()                 # 1.2: la app compilada enseña el diagnóstico básico y el avanzado
    for oculto in ("0", "false", "off", "no"):
        monkeypatch.setenv("ANDROMEDA_DIAGNOSTICS", oculto)
        assert not _diagnostics_available()
    monkeypatch.setenv("ANDROMEDA_DIAGNOSTICS", "1")
    assert _diagnostics_available()


def test_packaged_app_serves_both_diagnostics(monkeypatch, tmp_path):
    """La app compilada monta las dos pantallas, pero no graba nada hasta que se activa."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    code = (
        "import sys; sys.frozen = True\n"
        "from app.observability import diagnostics as d; assert d.is_enabled() is False\n"
        "from app import create_app; rutas = create_app().openapi()['paths']\n"
        "assert '/api/diagnostics/events' in rutas\n"
        "assert '/api/advdiag/state' in rutas\n"      # ADV-DIAG
    )
    env = {k: os.environ[k] for k in ("PATH", "HOME", "SYSTEMROOT", "TEMP") if k in os.environ}
    env |= {"PYTHONPATH": "backend", "ANDROMEDA_DATA_DIR": str(tmp_path)}
    r = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True, timeout=80)
    assert r.returncode == 0, r.stderr[-1500:]


def test_new_presentation_swapped_endings():
    raw = '[{"op":"set","path":"/slides","value":[{"title":"Tema"}]]}'
    result, error = tools.prepare_editor_patch({"ops": raw}, 1, kind="slides")
    assert not error and result["ops"][0]["value"] == [{"title": "Tema"}]
    assert tools.prepare_editor_patch({"ops": raw})[1]
    assert tools.prepare_editor_patch({"ops": raw.replace("/slides", "/blocks")}, 1)[1]
    assert tools.prepare_editor_patch({"ops": raw[:-2]}, 1)[1]
    doc = {"ops": raw.replace("/slides", "/blocks")}
    assert not tools.prepare_editor_patch(doc, kind="docs")[1]
    assert tools.prepare_editor_patch(doc, kind="slides")[1]


@pytest.mark.parametrize("suffix", ["}]}", "}]]}", "]}]"])
def test_nemotron_complete_values_only(suffix):
    raw = '[{"op":"set","path":"/slides","value":[{"bullets":["Sol"]' + suffix
    result, error = tools.prepare_editor_patch({"ops": raw}, 1, kind="slides")
    assert not error and result["ops"][0]["value"] == [{"bullets": ["Sol"]}]
    assert tools.prepare_editor_patch({"ops": raw.replace("Sol", 'Sol"')}, 1, kind="slides")[1]


def test_data_widget_swapped_closers():
    import json
    op = {"op": "add", "path": "/widgets/-", "value": {
        "id": "graf1", "kind": "bar", "title": "Ventas }]}", "sql": "SELECT mes, ventas FROM data"}}
    valid = json.dumps([op])
    raw = valid[:-2] + "]}"
    args = {"ops": raw, "base_revision": 2}
    expected = dict(args, ops=[op])
    assert tools.prepare_editor_patch(args, kind="data") == (expected, "")
    assert args["ops"] == raw
    assert tools.prepare_editor_patch({"ops": valid}, kind="data") == ({"ops": [op]}, "")
    for bad in (raw[:-1], raw.replace("add", "remove"), raw.replace("/widgets/-", "/source"),
                json.dumps([op, op])[:-2] + "]}", raw.replace('"id":', '"id":"otro","id":')):
        assert tools.prepare_editor_patch({"ops": bad}, kind="data")[1]
    for kind in ("", "docs", "slides", "sheet"):
        assert tools.prepare_editor_patch(args, kind=kind)[1]


def test_slides_missing_operation_closer():
    raw = '[{"op":"set","path":"/slides","value":[{"title":"Energía"}]]'
    result, error = tools.prepare_editor_patch({"ops": raw}, 1, kind="slides")
    assert not error and result["ops"][0]["value"] == [{"title": "Energía"}]
    assert tools.prepare_editor_patch({"ops": raw}, 2, kind="slides")[1]
    assert tools.prepare_editor_patch({"ops": raw}, kind="data")[1]
    assert tools.prepare_editor_patch({"ops": raw.replace("/slides", "/source")}, kind="slides")[1]


def test_single_slide_draft_hint():
    import json
    for total in (1, 3, 12):
        ops = json.loads(tools._draft_hint(total).split("sin comillas: ")[1])
        assert len(ops) == 1 and len(ops[0]["value"]) == total
        assert ops[0]["path"] == "/slides"
        assert tools.prepare_editor_patch({"ops": ops}, total, kind="slides") == ({"ops": ops}, "")


def test_extra_cover_only_on_complete_new_deck():
    cover = {"title": "Sol", "layout": "title"}
    patch = {"op": "set", "path": "/slides", "value": [cover, {"title": "Energía"}]}
    args = {"base_revision": 1, "ops": [patch, dict(cover, subtitle="Solar")]}
    result, error = tools.prepare_editor_patch(args, 2, kind="slides")
    assert not error and result == {"base_revision": 1, "ops": [patch]}
    assert len(args["ops"]) == 2
    for count, kind in [(None, "slides"), (3, "slides"), (2, "docs")]:
        assert tools.prepare_editor_patch(args, count, kind=kind)[0] == args
    for extra in [dict(cover, op="remove", path="/slides/1"), dict(cover, notes="Texto")]:
        original = {"ops": [patch, extra]}
        assert tools.prepare_editor_patch(original, 2, kind="slides")[0] == original


def test_explicit_ideas_blank_only():
    import json
    assert tools.requested_ideas("dos ideas explicadas cada una.") == 2
    assert tools.requested_ideas("3 ideas por diapositiva") == 3
    assert tools.requested_ideas("dos ideas en total <artifact_context>3 ideas por diapositiva") is None
    cover = {"title": "Sol", "layout": "title"}
    content = {"layout": "bullets", "title": "Usos", "bullets": ["a", "b", "c"]}
    op = {"op": "set", "path": "/slides", "value": [cover, content, cover]}
    raw = json.dumps([op])[:-4] + "]}]}"
    result, error = tools.prepare_editor_patch({"ops": raw}, 2, kind="slides", ideas=2)
    assert not error and result["ops"][0]["value"] == [cover, dict(content, bullets=["a", "b"])]
    assert tools.prepare_editor_patch({"ops": raw}, kind="slides", ideas=2)[1]
    args = {"ops": [op]}
    assert tools.prepare_editor_patch(args, kind="slides", ideas=2)[0] == args
    assert tools.prepare_editor_patch(args, 2, kind="slides")[0]["ops"][0]["value"][1] == content


def test_echoed_slide_list_is_exact():
    import json
    deck = [{"layout": "title", "title": "Sol"}, {"layout": "bullets", "bullets": ["Luz"]}]
    patch = {"op": "set", "path": "/slides", "value": deck}
    raw = json.dumps([patch, *deck]) + "}]"
    assert tools.prepare_editor_patch({"ops": raw}, 2, kind="slides") == ({"ops": [patch]}, "")
    assert tools.prepare_editor_patch({"ops": raw.replace("Sol", "Otro", 1)}, 2, kind="slides")[1]
    assert tools.prepare_editor_patch({"ops": raw}, kind="slides")[1]


def test_stray_cover_inside_slide_patch():
    raw = ('[{"op":"set","path":"/slides","value":[{"layout":"title","title":"Sol"}],'
           '{"layout":"title","title":"Portada","subtitle":"Sol"}]}')
    result, error = tools.prepare_editor_patch({"ops": raw}, 1, kind="slides")
    assert not error and result["ops"][0]["value"] == [{"layout": "title", "title": "Sol"}]
    for bad in [raw + "extra", raw.replace('"subtitle"', '"op"'), raw.replace('Portada', 'Bad"')]:
        assert tools.prepare_editor_patch({"ops": bad}, 1, kind="slides")[1]


def test_trailing_content_cannot_swallow_an_operation():
    raw = ('[{"op":"set","path":"/slides","value":[{"layout":"title","title":"Sol"}],'
           '{"layout":"bullets","title":"Extra","bullets":["Una"],"id":1}]')
    result, error = tools.prepare_editor_patch({"ops": raw}, 1, kind="slides")
    assert not error and len(result["ops"][0]["value"]) == 1
    assert tools.prepare_editor_patch({"ops": raw}, 2, kind="slides")[1]
    assert tools.prepare_editor_patch({"ops": raw.replace('"id"', '"op"')}, 1, kind="slides")[1]


def test_revision_must_be_explicit_and_consistent():
    raw = '[{"op":"set","path":"/slides","value":[{"title":"Sol"}],"base_revision":1}'
    for args in ({"ops": raw}, {"ops": raw, "base_revision": 1}):
        result, error = tools.prepare_editor_patch(args, 1, kind="slides")
        assert not error and result["base_revision"] == 1
        assert "base_revision" not in result["ops"][0]
    for args in ({"ops": raw, "base_revision": 2}, {"ops": raw[:-2]+"2}"},
                 {"ops": raw[:-2]+"true}"}, {"ops": raw.replace("/slides", "/source")}):
        assert tools.prepare_editor_patch(args, 1, kind="slides")[1]
    assert tools.prepare_editor_patch({"ops": raw}, kind="slides")[1]


def test_flat_draft_only_replaces_an_existing_allowed_tool():
    extra = dict(slide_count=3, slide_ideas=2, artifact_kind="slides", artifact_scope="x")
    registry = ToolRegistry()
    tools.register_artifact_tools(registry)
    patch_tool, read_tool = registry.get("artifact_patch"), registry.get("artifact_read")
    patch = {"function": {"name": "artifact_patch", "parameters": {}}}
    assert read_tool.shape is None
    for key in extra:
        assert patch_tool.shape(patch, dict(extra, **{key: None})) is patch
    fn = patch_tool.shape(patch, extra)["function"]
    assert patch["function"]["parameters"] == {}
    fields = set(fn["parameters"]["required"])
    assert fields == {"id", "base_revision", "cover", "title_1", "title_2",
                      "idea_1_1", "idea_1_2", "idea_2_1", "idea_2_2"}
    args = dict({key: key for key in fields}, id="x", base_revision=1)
    result, error = tools.prepare_editor_patch(args, 3, kind="slides", ideas=2)
    assert not error and result["id"] == "x" and result["base_revision"] == 1
    assert len(result["ops"]) == 1 and result["ops"][0]["path"] == "/slides"
    assert result["ops"][0]["value"][2]["bullets"] == ["idea_2_1", "idea_2_2"]
    for bad in (dict(args, title_1=" "), dict(args, extra=True), dict(args, base_revision=2)):
        assert tools.prepare_editor_patch(bad, 3, kind="slides", ideas=2)[1]
    assert tools.prepare_editor_patch(args, kind="slides", ideas=2)[1]


def test_explicit_numeric_sheet_value():
    numbers = tools.requested_numbers("El número 12 en B2, número 001 en A1 <artifact_context>número 3 en C4")
    assert numbers == {"B2": "12"}
    ops = [{"op": "cell_set", "ref": ref, "value": v} for ref, v in
           [("b2", "12"), ("B2", "120"), ("A1", "001"), ("C4", "3")]]
    result, error = tools.prepare_editor_patch({"ops": ops}, kind="sheet", numbers=numbers)
    assert not error
    assert [op["value"] for op in result["ops"]] == [12, "120", "001", "3"]
    assert ops[0]["value"] == "12"


def test_csv_empty_cells_and_formula_protection(tmp_path):
    import csv
    store = ArtifactStore(tmp_path / "csv")
    art = store.create("sheet", "Ventas", {"columns": 3, "rows": [["", "@ejemplo", 12]]})
    data = store.export(art["id"], "csv")[0]
    assert next(csv.reader(data.decode().splitlines())) == ["", "'@ejemplo", "12"]


def test_export_document_does_not_repeat_placeholder(tmp_path):
    import json
    from docx import Document
    from pypdf import PdfReader
    store = ArtifactStore(tmp_path / "docs")
    art = store.create("docs", "Notas", {"title": "Documento sin título", "blocks": [
        {"type": "heading", "level": 1, "text": "Huertos"},
        {"type": "paragraph", "text": "Un jardín urbano."}]})

    def export(fmt):
        return store.export(art["id"], fmt)[0]

    for text in [export("md").decode(), PdfReader(BytesIO(export("pdf"))).pages[0].extract_text(),
                 " ".join(p.text for p in Document(BytesIO(export("docx"))).paragraphs)]:
        assert "Documento sin título" not in text and text.count("Huertos") == 1
    assert "<title>Huertos</title>" in export("html").decode()
    assert json.loads(export("json"))["title"] == "Documento sin título"


def test_flat_draft_only_accepts_one_complete_surplus_group():
    args = dict(id="a", base_revision=1, cover="Jazz", title_1="Blues", idea_1_1="Raíces",
                title_2="Extra", idea_2_1="Más")
    prepared, error = tools.prepare_editor_patch(args, 2, kind="slides", ideas=1)
    assert not error and len(prepared["ops"][0]["value"]) == 2
    for extra in ("title_2", "idea_2_1"):
        incomplete = dict(args)
        del incomplete[extra]
        assert tools.prepare_editor_patch(incomplete, 2, kind="slides", ideas=1)[1]
    assert tools.prepare_editor_patch(dict(args, path="/other"), 2, kind="slides", ideas=1)[1]
