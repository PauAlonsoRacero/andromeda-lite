"""Ayudas compartidas por los tests HAR-A del agente 1 (bucle)."""
import asyncio

import pytest

from app.agent.tools import ToolContext, default_registry
from app.core.workspace import Workspace


def make_ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    w = Workspace(root=root.resolve())
    w.checkpoint = w.versions.begin("c", "turno", "agente")
    return w


def guion(*replies):
    vistos = []
    it = iter(replies)

    async def chat(messages, opts):
        vistos.append((list(messages), dict(opts)))
        return next(it)
    chat.vistos = vistos
    return chat


def call(name, **args):
    return {"name": name, "arguments": args}


def run(loop, msgs=None):
    return asyncio.run(loop.run(msgs or [{"role": "user", "content": "haz algo"}]))


@pytest.fixture
def ws(tmp_path):
    return make_ws(tmp_path)


__all__ = ["ToolContext", "default_registry", "make_ws", "guion", "call", "run", "ws"]
