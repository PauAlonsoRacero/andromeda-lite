"""HAR-A05: una sola fuente de «skill cargada» (router y use_skill) con el id real; chip, panel y traza ven el mismo id."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agent.skill_tools import canonical_id, record_loaded, register_skill_tools, resolve
from app.agent.tools import ToolContext, ToolError, ToolRegistry
from app.core.workspace import Workspace


class Reg:
    def __init__(self, *sks):
        self.skills = {s.id: s for s in sks}

    def get(self, sid):
        return self.skills.get(sid)

    def body_for(self, sk, max_tokens=0):
        return f"cuerpo de {sk.id}", ""


DW = SimpleNamespace(id="diseno-web", name="Diseño web")
PW = SimpleNamespace(id="crear-pagina-web", name="Crear página web")


def _ctx(tmp_path, reg):
    return ToolContext(workspace=Workspace(tmp_path), extra={"skill_registry": reg})


def test_resuelve_id_nombre_y_sin_tildes():
    r = Reg(DW, PW)
    for raw in ("diseno-web", "/Diseno-Web", "Diseño web", "diseño-web"):
        assert resolve(r, raw) is DW
    assert resolve(r, "crear página web") is PW
    assert resolve(r, "otra") is None and resolve(r, "") is None


def test_ambiguo_no_elige_al_azar():
    a, b = SimpleNamespace(id="web-a", name="Diseño web"), SimpleNamespace(id="web-b", name="diseno web")
    assert resolve(Reg(a, b), "diseño web") is None


def test_use_skill_registra_el_id_real_y_no_duplica_el_cuerpo(tmp_path):
    reg = ToolRegistry()
    register_skill_tools(reg)
    ctx = _ctx(tmp_path, Reg(DW, PW))
    out = reg.call("use_skill", {"name": "Crear página web"}, ctx)
    assert out.startswith("[Skill: crear-pagina-web") and "cuerpo de crear-pagina-web" in out
    assert ctx.extra["skills_loaded"] == [{"id": "crear-pagina-web", "reason": "tool"}]
    assert "ya está cargada" in reg.call("use_skill", {"name": "crear-pagina-web"}, ctx)
    assert canonical_id(ctx, "Crear página web") == "crear-pagina-web"


def test_router_y_herramienta_comparten_registro(tmp_path):
    reg = ToolRegistry()
    register_skill_tools(reg)
    ctx = _ctx(tmp_path, Reg(DW, PW))
    record_loaded(ctx, "diseno-web", "match")                     # lo que hace routes/agent.py al activar por el router
    assert "ya está cargada" in reg.call("use_skill", {"name": "Diseño web"}, ctx)
    reg.call("use_skill", {"name": "crear-pagina-web"}, ctx)
    assert [x["id"] for x in ctx.extra["skills_loaded"]] == ["diseno-web", "crear-pagina-web"]


def test_error_sigue_listando_disponibles(tmp_path):
    reg = ToolRegistry()
    register_skill_tools(reg)
    with pytest.raises(ToolError, match="Disponibles"):
        reg.call("use_skill", {"name": "nada"}, _ctx(tmp_path, Reg(DW)))


def test_la_ruta_registra_las_del_router_en_el_journal():
    src = (Path(__file__).resolve().parents[1] / "backend/app/routes/agent.py").read_text(encoding="utf-8")
    assert '_rec_skill(ctx, sk.id, _sel.reason)' in src
    assert 'loop._log("skill_load", name="router", title=_sl["id"], reason=_sl["reason"])' in src
