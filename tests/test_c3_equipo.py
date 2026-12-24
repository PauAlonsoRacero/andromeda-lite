"""C3: reintento de editores sin cambios y comparación por firma de las copias aisladas."""

import asyncio
import json
import os

import pytest

from app.agent import isolated_ws, subagents
from app.agent.loop import AgentLoop, ModelReply
from app.agent.permissions import PermissionEngine
from app.agent.registry import build_registry
from app.agent.tools import ToolContext
from app.core.workspace import Workspace


def run(root, *, quota=5, lazy=("d.py",), retry_env="1"):
    """Equipo de cuatro con planificación simulada. Los editores de `lazy` terminan sin editar en su primer intento."""
    profiles = {"editor": subagents.load()["editor"]}
    reg = build_registry(subagents=profiles, patch=True, web=False, cli=False, memory=False)
    ctx = ToolContext(Workspace(root), extra={"subagent_profiles": profiles})
    for letter in "abcd":
        (root / f"{letter}.py").write_text("x = 1\n")
    attempts = []

    async def approve(req):
        return True

    async def chat(messages, opts):
        if opts.get("format", {}).get("properties", {}).get("tasks"):
            return ModelReply(json.dumps(dict(tasks=[f"{x}.py cambio {i}" for i, x in enumerate("abcd")])))
        if len(messages) < 2 or not messages[1]["content"].startswith("TAREA:"):
            return ModelReply("Listo")
        if len(messages) > 2:
            return ModelReply('{"summary":"ok"}')
        text = messages[1]["content"]
        path = text.split()[1]
        retry = "REINTENTO" in text
        attempts.append((path, retry))
        if path in lazy and not retry:
            return ModelReply('{"summary":"Ya se cumple"}')
        return ModelReply("", [dict(name="edit_file", arguments=dict(path=path, find="x = 1", replace="x = 2"))])

    agent = AgentLoop(reg, chat, ctx, only_tools={"read_file", "edit_file", "apply_patch", "subagent_run"},
                      engine=PermissionEngine(reg, ctx.workspace, mode="ask"), approver=approve)
    agent._sub_budget = subagents.Budget(max_calls=quota)
    old = os.environ.get("ANDROMEDA_EDITOR_RETRY")
    if retry_env is not None:
        os.environ["ANDROMEDA_EDITOR_RETRY"] = retry_env
    try:
        asyncio.run(agent.run([dict(role="user", content="Reparte entre tu equipo la corrección del proyecto")]))
    finally:
        if retry_env is not None:
            os.environ.pop("ANDROMEDA_EDITOR_RETRY", None) if old is None else os.environ.update(ANDROMEDA_EDITOR_RETRY=old)
    actions = [e for e in agent.events if e["type"] == "tool"]
    retries = [e for e in agent.events if e["type"] == "subagent_retry"]
    return attempts, actions, retries


def test_retry_recovers_editor_without_changes(tmp_path):
    attempts, actions, retries = run(tmp_path)
    assert actions[0]["ok"], actions[0]["result"]
    assert ("d.py", True) in attempts and len(retries) == 1
    assert all(p.read_text() == "x = 1\n" for p in tmp_path.glob("*.py"))      # sigue siendo propuesta, sin integrar


def test_retry_keeps_calls_for_second_stage(tmp_path):
    # Con cinco llamadas, la primera etapa solo puede gastar una de sobra: la segunda etapa conserva sus dos.
    attempts, actions, retries = run(tmp_path, lazy=("a.py", "b.py"))
    assert len(retries) == 1 and not actions[0]["ok"]
    assert not any(path in ("c.py", "d.py") for path, _ in attempts)


@pytest.mark.parametrize("kwargs", [dict(quota=4), dict(retry_env="0"), dict(retry_env="")])
def test_no_retry_without_quota_or_disabled(tmp_path, kwargs):
    attempts, actions, retries = run(tmp_path, **kwargs)
    assert not retries and not actions[0]["ok"]
    assert ("d.py", True) not in attempts


def test_signature_skips_intact_files_and_detects_same_size_edits(tmp_path, monkeypatch):
    for i in range(30):
        (tmp_path / f"m{i}.py").write_text("x = 1\n")
    iso = isolated_ws.make(tmp_path)
    try:
        target = iso.root / "m3.py"
        st = target.stat()
        target.write_text("x = 9\n")                                  # mismo tamaño
        os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns))         # y misma mtime: solo ctime delata la escritura
        hashed = []
        real = isolated_ws._sha
        monkeypatch.setattr(isolated_ws, "_sha", lambda p: hashed.append(p) or real(p))
        assert iso.changes() == [dict(path="m3.py", status="modified", conflict=False)]
        assert [p.name for p in hashed if iso.root in p.parents] == ["m3.py"]   # los 29 intactos de la copia no se releen
        target.write_text("x = 1\n")                                  # vuelve al contenido original: sin cambios
        assert iso.changes() == []
    finally:
        iso.cleanup()


def test_retry_task_is_bounded():
    from app.agent.code_pair import retry_task
    from app.agent.subagent_tool import MAX_TASK_CHARS

    text = retry_task("x" * MAX_TASK_CHARS, "y" * 5000)
    assert len(text) <= MAX_TASK_CHARS and "REINTENTO" in text
