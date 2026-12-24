"""15-dic: una skill que solo puede lanzar la persona (p. ej. pendiente de gate) y que la persona ha lanzado con «/nombre»
puede leer sus propios references/. Antes, skill_resource lo rechazaba y los recursos quedaban inalcanzables hasta el gate.
Lo que NO cambia: el modelo no puede cargar por su cuenta una skill de ese tipo ni sus recursos, y scripts/ sigue fuera."""
from pathlib import Path

import pytest

from app.agent.skill_tools import record_loaded, register_skill_tools
from app.agent.tools import ToolContext, ToolError, ToolRegistry
from app.core.workspace import Workspace
from app.skills.loader import SkillRegistry


def _reg(tmp_path: Path) -> SkillRegistry:
    d = tmp_path / "skills" / "actas"
    (d / "references").mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: actas\ndescription: Resume actas. Úsala cuando pidan resumir un acta.\nlicense: MIT\n"
                                "metadata:\n  andromeda-review: pending\n---\n1. Si hace falta, lee references/guia.md.\n", encoding="utf-8")
    (d / "references" / "guia.md").write_text("GUIA-DE-ESTILO", encoding="utf-8")
    reg = SkillRegistry(tmp_path / "skills")
    reg.reload()
    return reg


def _tools():
    t = ToolRegistry()
    register_skill_tools(t)
    return t


def test_lanzada_por_la_persona_lee_sus_recursos(tmp_path):
    reg = _reg(tmp_path)
    ctx = ToolContext(workspace=Workspace(tmp_path), extra={"skill_registry": reg})
    record_loaded(ctx, "actas", "explicit")                       # «/actas»: la activó la persona
    assert "GUIA-DE-ESTILO" in _tools().call("skill_resource", {"name": "actas", "file": "references/guia.md"}, ctx)
    with pytest.raises(ToolError):
        _tools().call("skill_resource", {"name": "actas", "file": "../../fuera.md"}, ctx)


def test_el_modelo_no_puede_cargarla_ni_leer_sus_recursos(tmp_path):
    reg = _reg(tmp_path)
    ctx = ToolContext(workspace=Workspace(tmp_path), extra={"skill_registry": reg})
    with pytest.raises(ToolError, match="solo la puede lanzar la persona"):
        _tools().call("use_skill", {"name": "actas"}, ctx)
    with pytest.raises(ToolError):
        _tools().call("skill_resource", {"name": "actas", "file": "references/guia.md"}, ctx)
    record_loaded(ctx, "actas", "match")                          # cualquier otro motivo que no sea la persona: sigue cerrado
    with pytest.raises(ToolError, match="solo la puede lanzar la persona"):
        _tools().call("skill_resource", {"name": "actas", "file": "references/guia.md"}, ctx)
