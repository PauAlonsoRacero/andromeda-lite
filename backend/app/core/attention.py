"""NEW-90 — elementos de trabajo y atención: un solo sitio con lo que espera una decisión del usuario.

Reúne, en SOLO LECTURA, lo que ya existe en otros sitios (no crea otro almacén ni otro planificador):
- trabajos del agente parados esperando una aprobación (agent/jobs.py: `pending`);
- aprobaciones pendientes de acciones de archivo y llamadas MCP (core/permissions.APPROVALS);
- propuestas de «siguiente paso» de NEW-02 de una conversación concreta.
Cada elemento lleva origen, proyecto, conversación, estado y la ruta donde se responde (responder se hace EN SU ORIGEN, con su
autorización normal; aquí no se aprueba nada). Con `project` solo aparecen elementos de ese proyecto y los de otros no se
cuentan ni se nombran. En incógnito no hay títulos ni texto de la tarea.
"""
from __future__ import annotations


def _conv_index(convs: list[dict]) -> dict[str, dict]:
    out = {}
    for c in convs or []:
        if isinstance(c, dict) and c.get("id"):
            extra = c.get("extra") if isinstance(c.get("extra"), dict) else {}
            out[c["id"]] = {"project": c.get("project_id"), "title": c.get("title") or "",
                            "incognito": bool(c.get("incognito") or extra.get("incognito"))}
    return out


def collect(*, jobs: list = (), convs: list[dict] = (), approvals: list[dict] = (), next_steps: list[dict] = (),
            project: str | None = None) -> dict:
    """`jobs`: objetos Job (status, pending, meta, id, created). `approvals`: payloads de APPROVALS.list_pending().
    `next_steps`: propuestas activas (ya filtradas por su conversación). Devuelve {items, counts}."""
    idx = _conv_index(list(convs))
    items: list[dict] = []

    def visible(conv: str | None) -> tuple[bool, dict]:
        info = idx.get(conv or "", {})
        if project is not None and info.get("project") != project:
            return False, info
        return True, info

    for j in jobs or []:
        meta = j.meta if isinstance(getattr(j, "meta", None), dict) else {}
        n = len(getattr(j, "pending", {}) or {})
        if getattr(j, "status", "") != "waiting_approval" and not n:
            continue
        conv = meta.get("conv")
        ok, info = visible(conv)
        if not ok:
            continue
        incog = bool(meta.get("incognito") or info.get("incognito"))
        items.append({"kind": "agent_approval", "origin": "agent", "id": j.id, "conv": None if incog else conv,
                      "project": info.get("project"), "status": "waiting", "count": max(1, n),
                      "title": "" if incog else (str(meta.get("task", ""))[:120].strip() or info.get("title", "")),
                      "created": getattr(j, "created", None), "respond_at": f"/api/agent/jobs/{j.id}/approve"})
    for a in approvals or []:
        if not isinstance(a, dict):
            continue
        conv = a.get("conv") or a.get("conversation_id")
        if project is not None:
            ok, info = visible(conv)
            if not ok:
                continue                                   # sin conversación conocida no se muestra en la vista de un proyecto
        else:
            info = idx.get(conv or "", {})
        incog = bool(a.get("incognito") or info.get("incognito"))
        kind = a.get("kind") or "approval"
        items.append({"kind": kind, "origin": "mcp" if kind == "mcp_call" else "files", "conv": None if incog else conv,
                      "project": info.get("project"), "status": "waiting", "count": 1,
                      "title": "" if incog else str(a.get("tool") or a.get("action") or kind)[:80],
                      "created": None, "respond_at": "/api/files/actions/approve"})
    for s in next_steps or []:
        if not isinstance(s, dict):
            continue
        ok, info = visible(s.get("conv"))
        if not ok:
            continue
        items.append({"kind": "next_step", "origin": "suggestion", "id": s.get("id"), "conv": s.get("conv"),
                      "project": info.get("project"), "status": "proposed", "count": 1,
                      "title": f"{(s.get('operation') or {}).get('tool', '')} · {((s.get('evidence') or [{}])[0]).get('file', '')}"[:80],
                      "created": s.get("created_at"), "respond_at": f"/api/next-step/{s.get('id')}/accept"})
    counts: dict[str, int] = {}
    for it in items:
        counts[it["kind"]] = counts.get(it["kind"], 0) + it["count"]
    items.sort(key=lambda it: (it["status"] != "waiting", -(it.get("created") or 0)))
    return {"items": items, "counts": counts, "total": sum(counts.values()), "project": project}
