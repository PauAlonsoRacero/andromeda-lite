"""MAS-01: AgentSpec tipado y roles. Hijo más restringido; YAML inválido, roles y tools desconocidas rechazados."""
import asyncio

import pytest

from app.agent import subagents as sa
from app.agent.loop import ModelReply
from app.agent.registry import build_registry
from app.agent.tools import ToolContext
from app.core.workspace import Workspace


def _md(tmp_path, name, fm, body="x"):
    (tmp_path / f"{name}.md").write_text(f"---\n{fm}\n---\n{body}", encoding="utf-8")


def test_integrados_traen_rol_y_validan_contra_el_registro():
    specs = sa.load(known_tools=sa.known_tool_names(build_registry()))
    assert specs["explorador"].role == "worker" and set(specs) >= {"lector", "explorador", "verificador"}


def test_tool_desconocida_rechazada(tmp_path):
    _md(tmp_path, "a", "name: a\nmodel_level: fast\ntools: [read_file, herramienta_inventada]")
    sa.load(tmp_path)                                                    # sin registro no se puede juzgar
    with pytest.raises(sa.SubagentError, match="desconocidas.*herramienta_inventada"):
        sa.load(tmp_path, known_tools=sa.known_tool_names(build_registry()))


def test_rol_invalido_y_nombre_invalido_rechazados(tmp_path):
    _md(tmp_path, "a", "name: a\nmodel_level: fast\nrole: root")
    with pytest.raises(sa.SubagentError, match="rol"):
        sa.load(tmp_path)
    with pytest.raises(sa.SubagentError, match="nombre"):
        sa.validate_spec(sa.AgentSpec("../x", "d"))


def test_yaml_invalido_rechazado(tmp_path):
    (tmp_path / "a.md").write_text("---\nname: [\n---\nx", encoding="utf-8")
    with pytest.raises(sa.SubagentError):
        sa.load(tmp_path)


def test_lead_no_puede_ser_hijo(tmp_path):
    reg = build_registry()
    lead = sa.AgentSpec("jefe", "d", role="lead", tools=["read_file"])
    with pytest.raises(sa.SubagentError, match="no puede ejecutarse como subagente"):
        sa.effective_authority(lead, reg)
    ctx = ToolContext(Workspace(tmp_path), extra={})

    async def chat(m, o):
        return ModelReply("{}")
    with pytest.raises(sa.SubagentError, match="no puede ejecutarse"):
        asyncio.run(sa.run_subagent("jefe", "t", {}, registry=reg, chat=chat, ctx=ctx, specs={"jefe": lead}))


def test_hijo_siempre_mas_restringido_que_el_padre():
    reg = build_registry(run_command=True)
    todas = sorted(sa.known_tool_names(reg))
    spec = sa.AgentSpec("x", "d", tools=todas)                           # pide TODO
    a = sa.effective_authority(spec, reg)
    mutan = {t.name for t in reg._tools.values() if not t.read_only or t.external}
    assert a.tools and not (a.tools & mutan)                              # nada que escriba, ejecute o salga a la red
    assert a.mode == "plan" and not a.may_write and not a.may_delegate and a.max_depth == 1
    padre = {"read_file"}                                                 # el padre solo tiene una herramienta
    assert sa.effective_authority(spec, reg, parent_only=padre).tools == frozenset({"read_file"})
    assert sa.effective_authority(spec, reg, parent_only=set()).tools == frozenset()


def test_run_subagent_rechaza_tool_desconocida(tmp_path):
    reg = build_registry()
    spec = sa.AgentSpec("x", "d", tools=["read_file", "no_existe"])
    ctx = ToolContext(Workspace(tmp_path), extra={})

    async def chat(m, o):
        return ModelReply("{}")
    with pytest.raises(sa.SubagentError, match="desconocidas"):
        asyncio.run(sa.run_subagent("x", "t", {}, registry=reg, chat=chat, ctx=ctx, specs={"x": spec}))
