"""Code con dos propuestas, sin conexión ni datos personales."""

import asyncio
import time

import pytest

from app.agent import isolated_ws, subagents
from app.agent.loop import AgentLoop, ModelReply
from app.agent.permissions import PermissionEngine
from app.agent.registry import build_registry
from app.agent.tools import ToolContext
from app.core.workspace import Workspace


def run(root, *, allow=True, second="b.py", syntax=False, mutate=False, cancel=False, quota=2, tokens=None):
    profiles = {"editor": subagents.load()["editor"]}
    reg = build_registry(subagents=profiles, patch=True, web=False, cli=False, memory=False)
    ctx = ToolContext(Workspace(root), extra={"subagent_profiles": profiles})
    for name in ("a.py", "b.py"):
        (root / name).write_text("x = 1")
    approvals, calls = [], []

    async def approve(req):
        approvals.append(req.preview)
        return allow

    async def chat(messages, opts):
        if cancel:
            raise asyncio.CancelledError
        path = "a.py" if "a.py" in messages[1]["content"] else second
        if mutate and calls and calls[0] != path:
            (root / calls[0]).write_text("x = 42")
        calls.append(path)
        if len(messages) > 2:
            return ModelReply('{"summary":"ok"}')
        return ModelReply(
            "",
            [{"name": "edit_file", "arguments": dict(path=path, find="x = 1", replace="x =" if syntax else "x = 2")}],
        )

    agent = AgentLoop(
        reg,
        chat,
        ctx,
        only_tools={"read_file", "edit_file", "apply_patch", "subagent_run"},
        engine=PermissionEngine(reg, ctx.workspace, mode="ask"),
        approver=approve,
    )
    agent._t0 = time.monotonic()
    agent._sub_budget = subagents.Budget(max_calls=quota, max_tokens=tokens)
    job = dict(name="editor", task="Primero a.py", parallel_task="Segundo " + second)
    result = asyncio.run(agent._run_call(dict(name="subagent_run", arguments=job)))
    return result, approvals, calls, [e for e in agent.events if e["type"].startswith("subagent_")]


@pytest.mark.parametrize("workers", ["1", "2"])
def test_pair(tmp_path, monkeypatch, workers):
    monkeypatch.setenv("ANDROMEDA_CODE_WORKERS", workers)
    text, shown, calls, ev = run(tmp_path)
    assert len(shown) == 1 and "Primero a.py" in shown[0] and "Segundo b.py" in shown[0]
    assert text.count("+x = 2\n\\ No newline") == 2 and text.index("a.py") < text.index("b.py")
    assert len(calls) == 4 and calls[0] == calls[1] and calls[2] == calls[3]
    assert len({e["child_id"] for e in ev}) == 2
    assert {e["part"] for e in ev} == {1, 2}
    assert all(p.read_text() == "x = 1" for p in tmp_path.glob("*.py"))


@pytest.mark.parametrize("opts", [dict(allow=False), dict(quota=1), dict(tokens=999)])
def test_no_start(tmp_path, opts):
    _, _, calls, ev = run(tmp_path, **opts)
    assert not calls and not ev


@pytest.mark.parametrize(
    "opts,reason",
    [(dict(second="a.py"), "Conflicto"), (dict(syntax=True), "Python inválido"), (dict(mutate=True), "original")],
)
def test_bad_proposal(tmp_path, opts, reason):
    text, *_ = run(tmp_path, **opts)
    assert reason in text and "+x = 2" not in text


def test_cancel_cleans_copies(tmp_path, monkeypatch):
    make = isolated_ws.make
    roots = []

    def track(src):
        iso = make(src)
        roots.append(iso.root)
        return iso

    monkeypatch.setattr(isolated_ws, "make", track)
    with pytest.raises(asyncio.CancelledError):
        run(tmp_path, cancel=True)
    assert roots and all(not p.exists() for p in roots)


def test_http_format_error_is_local(tmp_path):
    import httpx
    from app.inference.backend import OllamaRequestError

    seen = []

    async def chat(messages, opts):
        seen.append(opts)
        if "tools" in opts:
            r = httpx.Response(
                500,
                request=httpx.Request("POST", "http://localhost/api/chat"),
                json={"error": "invalid arguments in call to tool find_files"},
            )
            raise OllamaRequestError.from_response(r)
        return ModelReply('{"message":"listo","tool_calls":[]}')

    result = asyncio.run(
        subagents.run_subagent(
            "explorador", "lee", registry=build_registry(), ctx=ToolContext(Workspace(tmp_path)), chat=chat
        )
    )
    assert "listo" in result["summary"]
    assert len(seen) == 2 and "format" in seen[-1]


def test_natural_delegation():
    from app.agent.tool_prune import nombradas

    schemas = [{"function": {"name": "subagent_run"}}]
    assert nombradas(schemas, "Divide el trabajo entre dos editores") == {"subagent_run"}
    assert not nombradas(schemas, "Corrige este error")


def test_overlap(tmp_path, monkeypatch):
    import threading

    make = isolated_ws.make
    together = threading.Barrier(2)

    def create(src):
        together.wait(timeout=3)
        return make(src)

    monkeypatch.setenv("ANDROMEDA_CODE_WORKERS", "2")
    monkeypatch.setattr(isolated_ws, "make", create)
    text, *_ = run(tmp_path)
    assert "Propuesta 2/2" in text


def test_pair_hint_only_editor():
    from app.agent.subagent_tool import pair_guidance

    request = "Delega en dos editores en paralelo"
    assert not pair_guidance({}, request)
    assert not pair_guidance(subagents.load(), "Corrige este error")
    assert "parallel_task" in pair_guidance(subagents.load(), request)
