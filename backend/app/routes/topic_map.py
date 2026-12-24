"""routes/topic_map.py — NEW-80: mapa de temas (solo lectura, opcional: `andromeda_topic_map`, apagado de serie).

GET /api/topic-map?project=ID → temas del proyecto (sus archivos + su memoria); sin `project`, de lo global. No cruza proyectos.
Sin la opción activada responde `enabled: false` y no lee nada.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/topic-map", tags=["Memory"])


@router.get("")
async def topic_map(request: Request, project: str = "") -> JSONResponse:
    from app.chats import topic_map as tm
    from app.platform_support.flags import get_flag
    st = request.app.state
    if not get_flag(st.settings, "andromeda_topic_map"):
        return JSONResponse({"enabled": False, "topics": [], "related": [], "reason": "desactivado (andromeda_topic_map)"})
    pid = (project or "").strip()[:128] or None
    cache = None
    if pid:
        from app.memory import projects
        try:
            projects.project_root(pid)
        except projects.ProjectError as exc:
            raise HTTPException(400, str(exc)) from exc
        if (projects._data_dir() / "project_vectors.db").exists():      # solo lectura: no se crea la caché si no existe
            from app.memory.project_rag import cache_for
            cache = cache_for(projects._data_dir())
    res = await asyncio.to_thread(tm.for_scope, store=getattr(st, "memory_store", None), project_id=pid,
                                  rag_index=getattr(st, "rag_index", None), vector_cache=cache)
    return JSONResponse({"enabled": True, "scope": f"project:{pid}" if pid else "global", **tm.public(res)})
