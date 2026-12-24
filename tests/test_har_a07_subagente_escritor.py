"""HAR-A07: subagente que ESCRIBE en una copia aislada (solo Code); el proyecto no cambia; vuelve una propuesta con diff y
presupuesto agregado visible. Secuencial: sigue habiendo un solo LLM activo."""
import asyncio
import json

import pytest

from app.agent import isolated_ws
from app.agent import subagent_tool as stool
from app.agent import subagents as sa
from app.agent.loop import ModelReply
from app.agent.registry import build_registry
from app.agent.tools import ToolContext
from app.core.workspace import Workspace


@pytest.fixture
def ws(tmp_path):
    w = tmp_path / "w"
    (w / "src").mkdir(parents=True)
    (w / "src" / "app.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (w / "node_modules").mkdir()
    (w / "node_modules" / "x.js").write_text("pesado", encoding="utf-8")
    return w


def _guion(*resp):
    it = iter(resp)

    async def chat(messages, opts):
        return next(it)
    return chat


def _run(ws, chat, *, patch=True, budget=None, events=None):
    reg = build_registry(patch=patch, web=False, documents=False, memory=False, cli=False)
    specs = sa.load()
    ctx = ToolContext(Workspace(ws))
    return asyncio.run(sa.run_subagent("editor", "cambia f para que devuelva 2", {}, registry=reg, chat=chat, ctx=ctx,
                                       specs=specs, budget=budget or sa.Budget(), on_event=(events.append if events is not None else None)))


def test_perfil_editor_valido_y_solo_en_code(tmp_path):
    specs = sa.load()
    assert specs["editor"].writes is True and specs["editor"].role == "worker"
    assert "editor" not in stool.available_profiles(None)
    assert "editor" in stool.available_profiles(None, code=True)


def test_writes_solo_en_worker_y_booleano():
    with pytest.raises(sa.SubagentError):
        sa.validate_spec(sa.AgentSpec("x", "", role="reviewer", writes=True))
    with pytest.raises(sa.SubagentError):
        sa.validate_spec(sa.AgentSpec("x", "", writes="true"))


def test_escribe_en_la_copia_y_devuelve_propuesta(ws):
    ev = []
    chat = _guion(ModelReply("", [{"name": "edit_file", "arguments": {"path": "src/app.py", "find": "return 1", "replace": "return 2"}}]),
                  ModelReply("", [{"name": "write_file", "arguments": {"path": "src/nuevo.py", "content": "X = 1\n"}}]),
                  ModelReply('{"summary": "f devuelve 2", "citations": ["src/app.py"]}'))
    out = _run(ws, chat, events=ev)
    assert (ws / "src" / "app.py").read_text(encoding="utf-8") == "def f():\n    return 1\n"     # el proyecto NO cambia
    assert not (ws / "src" / "nuevo.py").exists()
    estados = {c["path"]: c["status"] for c in out["changes"]}
    assert estados == {"src/app.py": "modified", "src/nuevo.py": "added"}
    assert "-    return 1" in out["patch"] and "+    return 2" in out["patch"] and "+X = 1" in out["patch"]
    txt = sa.as_data(out)
    assert "COPIA aislada" in txt and "el proyecto no ha cambiado" in txt
    ini = next(e for e in ev if e["type"] == "subagent_start")
    fin = next(e for e in ev if e["type"] == "subagent_done")
    assert ini["isolated"] is True and "apply_patch" in ini["tools"]
    assert fin["changes"] == 2 and fin["budget_used"] == 1 and fin["budget_max"] == sa.MAX_PER_TASK and fin["budget_tokens"] >= fin["tokens"]


def test_no_puede_borrar_ni_ejecutar_y_limpia_la_copia(ws, monkeypatch):
    creadas = []
    real = isolated_ws.make

    def espia(src):
        iso = real(src)
        creadas.append(iso.root)
        return iso
    monkeypatch.setattr(isolated_ws, "make", espia)
    chat = _guion(ModelReply("", [{"name": "delete", "arguments": {"path": "src/app.py"}}]),
                  ModelReply('{"summary": "nada", "citations": []}'))
    out = _run(ws, chat)
    assert out["changes"] == [] and (ws / "src" / "app.py").exists()
    assert creadas and not creadas[0].exists()                         # la copia temporal se borra siempre
    assert "no cambió ningún archivo" in sa.as_data(out)


def test_fuera_de_code_se_rechaza(ws):
    with pytest.raises(sa.SubagentError, match="Andromeda Code"):
        _run(ws, _guion(), patch=False)


def test_conflicto_si_el_original_cambia_mientras_tanto(ws):
    iso = isolated_ws.make(ws)
    try:
        (iso.root / "src" / "app.py").write_text("def f():\n    return 2\n", encoding="utf-8")
        (ws / "src" / "app.py").write_text("def f():\n    return 3\n", encoding="utf-8")
        assert iso.changes() == [{"path": "src/app.py", "status": "modified", "conflict": True}]
        assert not (iso.root / "node_modules").exists()               # carpetas pesadas fuera
    finally:
        iso.cleanup()


def test_proyecto_demasiado_grande_se_rechaza(ws, monkeypatch):
    monkeypatch.setattr(isolated_ws, "MAX_FILES", 0)
    with pytest.raises(sa.SubagentError, match="demasiado grande"):
        _run(ws, _guion())


def test_bound_acota_la_propuesta():
    r = stool.bound({"summary": "x", "patch": "p" * 50_000, "changes": [{"path": str(i)} for i in range(500)]})
    assert len(r["patch"]) <= isolated_ws.MAX_PATCH_CHARS + 200 and len(r["changes"]) == 200


def test_permiso_describe_la_copia(ws):
    from app.agent.permissions import PermissionEngine
    reg = build_registry(patch=True, web=False, documents=False, memory=False, cli=False, subagents={"editor": sa.load()["editor"]})
    d = PermissionEngine(reg, Workspace(ws)).decide("subagent_run", {"name": "editor", "task": "t"})
    assert d.action == "ask" and "COPIA aislada" in d.reason
    d = PermissionEngine(reg, Workspace(ws)).decide("subagent_run", {"name": "explorador", "task": "t"})
    assert "solo lectura" in d.reason
