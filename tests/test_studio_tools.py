"""Herramientas por secciones del agente: crear desde un Blueprint, inspeccionar, cambiar una sección y medir. Con las mismas guardias que las de siempre."""
from __future__ import annotations

import json

import pytest

from app.artifacts import capabilities, tools
from app.core.workspace import Workspace
from app.execution.tools import ToolContext, ToolError, ToolRegistry

SECS = [{"layout_id": "hero", "title": "Plan"}, {"layout_id": "timeline", "title": "Fases", "steps": [{"title": "Uno"}, {"title": "Dos"}]}]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(tools._paths, "data_dir", lambda: tmp_path / "datos")
    reg = ToolRegistry()
    tools.register_artifact_tools(reg)
    ctx = ToolContext(workspace=Workspace(root=tmp_path / "w"))

    def llama(name, **a):
        return json.loads(reg.get(name).handler(ctx, a))
    return reg, ctx, llama


def test_recorrido_del_agente(env):
    reg, ctx, llama = env
    seco = llama("env_create_blueprint", env_type="slides", title="Plan", sections=SECS, dry_run=True)
    assert seco["blueprint"]["sections"][1]["id"] == "s2" and not tools.store().list()
    a = llama("env_create_blueprint", env_type="slides", title="Plan", sections=SECS, theme="tech_slate")
    i = llama("env_inspect", id=a["id"])
    assert [s["id"] for s in i["sections"]] == a["sections"] and i["style"]["theme"] == "tech_slate" and "content" not in json.dumps(i)
    assert llama("env_inspect", id=a["id"], section="s2")["content"]["title"] == "Fases"
    antes = {s["id"]: s["hash"] for s in i["sections"]}
    p = llama("env_patch_section", id=a["id"], section="s2", content={"title": "Etapas"})
    desp = {s["id"]: s["hash"] for s in llama("env_inspect", id=a["id"])["sections"]}
    assert p["revision"] == 2 and desp["s1"] == antes["s1"] and desp["s2"] != antes["s2"]
    v = llama("env_visual_check", id=a["id"], section="s2", compare_to=1)
    assert v["ok"] and v["diff"]["changed"] > 0
    assert tools.store().producer(a["id"], 2) == "agent"


def test_guardias(env, monkeypatch):
    reg, ctx, llama = env
    a = llama("env_create_blueprint", env_type="slides", title="Plan", sections=SECS)
    from app.artifacts import selection
    s = tools.store()
    selection.set_active(s, a["id"], {"kind": "slide_field", "slide": 0, "field": "title", "base_revision": 1})
    with pytest.raises(ToolError, match="seleccionó una región"):
        llama("env_patch_section", id=a["id"], section="s2", content={"title": "x"})
    ctx.extra["incognito"] = True
    for n in ("env_inspect", "env_create_blueprint", "env_patch_section", "env_visual_check"):
        with pytest.raises(ToolError, match="incógnito"):
            reg.get(n).handler(ctx, {"id": a["id"]})
    ctx.extra.pop("incognito")
    for malo in (dict(env_type="slides", title="x", sections=[{"layout_id": "kpi_3col", "title": "t"}]), dict(env_type="data", title="x", sections=[{"layout_id": "data_story", "title": "t"}]), dict(env_type="nada", title="x", sections=SECS)):
        with pytest.raises(ToolError):
            llama("env_create_blueprint", **malo)
    with pytest.raises(ToolError):
        llama("env_inspect", id="../../etc")


def test_en_un_entorno_abierto_solo_se_toca_ese_artefacto(env):
    reg, ctx, llama = env
    a = llama("env_create_blueprint", env_type="slides", title="Plan", sections=SECS)
    ctx.extra["artifact_scope"] = "otro00000000"
    for n, args in (("env_patch_section", {"id": a["id"], "section": "s1", "content": {"title": "x"}}), ("env_inspect", {"id": a["id"]}), ("env_create_blueprint", {"env_type": "slides", "title": "x", "sections": SECS})):
        with pytest.raises(ToolError, match="solo permite"):
            reg.call(n, args, ctx)
    assert tools.store().get(a["id"])["revision"] == 1


def test_una_hoja_con_una_formula_rota_no_la_entrega_el_agente(env):
    reg, ctx, _ = env
    h = tools.store().create("sheet", "H", {"columns": 2, "rows": [["a", "b"], [1, "=1/0"]]})
    with pytest.raises(ToolError, match="fórmulas con error"):
        reg.get("artifact_export").handler(ctx, {"id": h["id"], "format": "xlsx"})


def test_perfiles():
    for k in ("docs", "slides", "sheet", "design", "whiteboard", "page", "data"):
        t = capabilities.PROFILES[k].tools
        assert {"env_inspect", "env_visual_check", "env_patch_section"} <= t and "env_create_blueprint" not in t
