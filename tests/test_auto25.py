"""Plan de Code a partir de una petición libre, sin servicios externos."""

import asyncio
import json

import pytest

from app.agent import code_plan, subagents
from app.agent.loop import AgentLoop, ModelReply
from app.agent.permissions import PermissionEngine
from app.agent.registry import build_registry
from app.agent.tools import ToolContext
from app.core.workspace import Workspace


def run(root, *, allow=True, quota=4, paths="abcd", mutate=False, invalid=False, collide=False):
    profiles = {"editor": subagents.load()["editor"]}
    reg = build_registry(subagents=profiles, patch=True, web=False, cli=False, memory=False)
    ctx = ToolContext(Workspace(root), extra={"subagent_profiles": profiles})
    for letter in "abcd":
        (root / f"{letter}.py").write_text("x = 1\n")
    shown, visits = [], []

    async def approve(req):
        shown.append(req.preview)
        return allow

    async def chat(messages, opts):
        if opts.get("format", {}).get("properties", {}).get("tasks"):
            return ModelReply(json.dumps(dict(tasks=[f"{letter}.py cambio {i}" for i, letter in enumerate(paths)])))
        if len(messages) < 2 or not messages[1]["content"].startswith("TAREA:"):
            return ModelReply("Listo")
        if len(messages) > 2:
            return ModelReply('{"summary":"ok"}')
        text = messages[1]["content"]
        path = text.split()[1]
        if collide and path=="d.py":
            path="a.py"
        visits.append((path, "propuestas_sin_aplicar" in text))
        if mutate and path == "c.py":
            (root / "a.py").write_text("x = 5\n")
        return ModelReply(
            "", [dict(name="edit_file", arguments=dict(path=path, find="x = 2" if collide and "d.py cambio" in text else "x = 1", replace="x =" if invalid else ("x = 3" if collide and "d.py cambio" in text else "x = 2")))]
        )

    agent = AgentLoop(
        reg,
        chat,
        ctx,
        only_tools={"read_file", "edit_file", "apply_patch", "subagent_run"},
        engine=PermissionEngine(reg, ctx.workspace, mode="ask"),
        approver=approve,
    )
    agent._sub_budget = subagents.Budget(max_calls=quota)
    asyncio.run(agent.run([dict(role="user", content="Reparte entre tu equipo la corrección del proyecto")]))
    return (
        shown,
        visits,
        [e for e in agent.events if e["type"] == "tool"],
        [e for e in agent.events if e["type"] == "subagent_done"],
    )


def test_four(tmp_path):
    shown, visits, actions, done = run(tmp_path)
    assert len(shown) == 1 and all(f"{x}.py" in shown[0] for x in "abcd")
    assert sorted(visits) == [(f"{x}.py", x in "cd") for x in "abcd"]
    assert {e["part"] for e in done} == {1, 2, 3, 4}
    assert all(e["parts"] == 4 for e in done)
    assert actions[0]["ok"]
    assert all(p.read_text() == "x = 1\n" for p in tmp_path.glob("*.py"))


@pytest.mark.parametrize("kwargs", [dict(allow=False), dict(quota=3), dict(paths="abc"),dict(paths="abca")])
def test_no_partial_start(tmp_path, kwargs):
    _, visits, _, done = run(tmp_path, **kwargs)
    assert not visits and not done


@pytest.mark.parametrize("kwargs", [dict(collide=True), dict(mutate=True)])
def test_stage_conflict(tmp_path, kwargs):
    _, _, actions, _ = run(tmp_path, **kwargs)
    assert not actions[0]["ok"] and "Conflicto" in actions[0]["result"]


def test_stage_one_failure(tmp_path):
    _, visits, actions, _ = run(tmp_path, invalid=True)
    assert not actions[0]["ok"] and len(visits) == 2


def test_not_for_pairs_or_disabled():
    profiles = subagents.load()
    schemas = [{"function": {"name": "subagent_run"}}]
    assert not code_plan.eligible("Reparte el proyecto entre dos editores", schemas, profiles)
    assert not code_plan.eligible("Delega el proyecto", [], profiles)
    assert not code_plan.eligible("Delega el proyecto", schemas, {})


def test_signatures_respect_policy(tmp_path):
    reg = build_registry()
    ctx = ToolContext(Workspace(tmp_path))
    (tmp_path / "a.py").write_text("def suma(x, y=145):\n    return x+y")
    (tmp_path / "b.py").write_text("def incorrecto(x): pass")
    (tmp_path / "enlace.py").symlink_to(tmp_path / "b.py")
    engine = PermissionEngine(reg, ctx.workspace, mode="ask")
    from app.agent.permissions import Decision

    engine.decide = lambda name, args: Decision("allow" if args["path"] == "a.py" else "deny")
    assert json.loads(code_plan.signatures(ctx, engine)) == [["a.py", "suma", ["x", "y"]]]


def test_project_intent():
    assert code_plan.requested("Corrige el proyecto. Cambia pedidos; actualiza stock; calcula impuestos; revisa envíos")
    assert code_plan.requested("Implementa estos módulos\n- pagos\n- ventas\n- almacén\n- transporte")
    assert not code_plan.requested("Corrige el proyecto para usar una sola ruta")
    assert not code_plan.requested("Corrige el proyecto sin delegar. A; B; C; D")
    assert not code_plan.requested("No uses subagentes")


def test_reconcile_unambiguous_parameters_and_explicit_targets():
    info = json.dumps([["stock.py", "restan", ["alta", "baja"]], ["ventas.py", "neto", ["total", "rebaja"]]])
    wrong = ["En stock.py, resta rebaja al total", "En stock.py, resta baja a alta"]
    assert code_plan.reconcile(wrong, info, "Corrige el proyecto") == ["En ventas.py, resta rebaja al total", wrong[1]]
    assert code_plan.reconcile(wrong, info, "Corrige stock.py") is None
    assert code_plan.reconcile(wrong[:1], info, "Usa stock.py") == wrong[:1]
    assert code_plan.reconcile(["En stock.py calcula el total"], info, "general") == ["En stock.py calcula el total"]


def test_reconcile_ambiguous():
    info = json.dumps([[name, "f", ["total", "rebaja"]] for name in ("uno.py", "dos.py")])
    tasks = ["En otro.py, resta rebaja al total"]
    assert code_plan.reconcile(tasks, info, "Corrige el proyecto") == tasks


def test_isolated_walk_keeps_nested_files_and_skips_links(tmp_path):
    from app.agent import isolated_ws

    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "code.py").write_text("foo = 1")
    (tmp_path / "link").symlink_to(sub, target_is_directory=True)
    (tmp_path / "alias.py").symlink_to(sub / "code.py")
    assert [rel for rel, _ in isolated_ws._walk(tmp_path)] == ["sub/code.py"]
