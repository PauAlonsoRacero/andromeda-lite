"""Prioritize schemas already visible to this job. Never register or invoke tools."""
import asyncio
import re


def shortlist(schemas, extra):
    names = {s["function"]["name"] for s in schemas}
    focus = set(extra.get("tool_matches", ()))
    route = extra.get("capability_route") or {}
    if route.get("outcome") == "ROUTE":
        kind, _, key = (route.get("capability") or "").partition(":")
        if kind == "skill":
            focus.add("use_skill")
        elif kind == "agent":
            focus.add("subagent_run")
        elif kind == "mcp" and "__" in key:
            from app.agent.hooks import mcp_tool_name
            focus.add(mcp_tool_name(*key.split("__", 1)))
    reg = extra.get("skill_registry")
    for item in (extra.get("skills_loaded") or [])[-3:]:
        sk = reg.get(item["id"]) if reg and isinstance(item, dict) and item.get("id") else None
        declared = getattr(sk, "allowed_tools", None) or []
        if isinstance(declared, str):
            declared = re.split(r"[,\s]+", declared)
        focus.update(n for n in list(declared)[:4] if isinstance(n, str))
    return names & focus


def rank(query, tools, embedder=None):
    from app.capabilities.registry import CapabilityRegistry, from_mcp_tool
    from app.capabilities.retrieval import HybridRetriever
    from app.capabilities.embedder import VersionedIndex
    registry = CapabilityRegistry()
    ids = {}
    for name, description in tools:
        server, _, method = name.removeprefix("mcp__").partition("__")
        cap = from_mcp_tool(server, method or name, description[:320])
        registry.upsert(cap)
        ids[cap.id] = name
    ret = HybridRetriever(embedder, VersionedIndex("job") if embedder else None)
    ret.sync(registry)
    hits = ret.search(query, registry.searchable(), max_k=3).hits
    return [ids[h.id] for h in hits if h.confidence >= .35 and (h.lex > 0 or h.cos >= .7)][:2]


async def focus(loop, query):
    """Use only the local warm embedder. No persistent connector index or extra model load."""
    extra = loop.ctx.extra
    extra["tool_matches"] = []
    if not query or extra.get("incognito"):
        return
    tools = [(name, loop.registry.get(name).description) for name in loop.registry.names(loop.mode)
             if (name.startswith("mcp__") or name == "cli") and (loop.only_tools is None or name in loop.only_tools)]
    if not tools:
        return
    query = query[:2000]
    cli = next((desc for name, desc in tools if name == "cli"), "")
    bins = re.search(r"perfil \(([^)]+)\)", cli)
    if bins and any(re.search(r"(?<![\w-])"+re.escape(b.strip())+r"(?![\w-])", query, re.I)
                    for b in bins[1].split(",") if b.strip()):
        extra["tool_matches"].append("cli")
    if len(tools) == 1 and cli:
        return
    embedder = getattr(loop, "focus_embedder", None)
    if embedder and len(tools) <= 16:
        try:
            matches = await asyncio.wait_for(asyncio.to_thread(rank, query, tools, embedder), .65)
        except Exception:
            matches = rank(query, tools)
    else:
        matches = rank(query, tools)
    extra["tool_matches"].extend(matches)
