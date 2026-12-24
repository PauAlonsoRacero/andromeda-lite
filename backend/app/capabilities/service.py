"""service.py — pegamento entre los subsistemas existentes y el enrutador de capacidades (apagado por defecto).

`ANDROMEDA_CAPABILITY_ROUTER=1` lo activa. No cambia ninguna ruta ni el bucle del agente por sí solo: devuelve una
`CapabilityDecision` que el llamador decide usar. Reutiliza el embebedor compartido (AND-312)."""
from __future__ import annotations

import os

from . import registry as R
from .decision import RouterContext, route_capabilities
from .embedder import Embedder, HashEmbedder, VersionedIndex
from .filters import FilterPolicy
from .retrieval import HybridRetriever


def enabled() -> bool:
    return os.environ.get("ANDROMEDA_CAPABILITY_ROUTER", "1") != "0"        # mismo criterio que agent_hook.enabled()


def rebuild_registry(reg: R.CapabilityRegistry | None = None, *, skills=(), plugins=(), mcp_tools=(), subagents=()) -> tuple[R.CapabilityRegistry, dict]:
    """Sincroniza por hash cada tipo; lo no aprobado queda en el registro pero NO es buscable."""
    reg = reg or R.CapabilityRegistry()
    st = {
        "skill": reg.sync_kind("skill", [R.from_skill(s) for s in skills]),
        "plugin": reg.sync_kind("plugin", [R.from_plugin(p) for p in plugins]),
        "mcp_tool": reg.sync_kind("mcp_tool", [R.from_mcp_tool(*t[:3], **(t[3] if len(t) > 3 else {})) for t in mcp_tools]),
        "subagent": reg.sync_kind("subagent", [R.from_subagent(a) for a in subagents]),
    }
    return reg, st


def make_context(reg: R.CapabilityRegistry, embedder: Embedder | None = None, *, index_path=None, policy: FilterPolicy | None = None, **kw) -> RouterContext:
    emb = embedder or HashEmbedder()
    ret = HybridRetriever(emb, VersionedIndex("capabilities", index_path))
    ret.sync(reg)
    return RouterContext(registry=reg, retriever=ret, policy=policy or FilterPolicy(), **kw)


def route(query: str, ctx: RouterContext, **kw):
    return route_capabilities(query, ctx, **kw)
