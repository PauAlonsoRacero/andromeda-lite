"""console.py — NEW-47: consola única de agentes («qué necesita atención»).

Agrega los trabajos del agente (JobManager: en vivo + diario) en cuatro grupos por prioridad: necesita aprobación → fallida → en curso →
completada (y cancelada/interrumpida). Por trabajo: tiempo MEDIDO (creado → fin, o hasta ahora), tokens MEDIDOS de los eventos `usage`
(sin eventos: desconocido) y coste — los modelos locales no tienen precio, así que es «desconocido» salvo que el trabajo traiga un coste
medido en `meta.cost` — y el enlace a su traza (`/api/agent/jobs/{id}`).

Aprobar desde la consola usa EL MISMO flujo (`JobManager.approve`) con el argumento exacto: el cliente devuelve la huella de la
petición que se le mostró (sha256 de herramienta + argumentos canónicos); si no coincide con la pendiente → 409 y no se aprueba. El
alcance es siempre «una vez»: la consola nunca amplía permisos a la sesión.

Avisos: solo id del trabajo, tipo, prioridad y nombre de la herramienta; nunca título, argumentos, vista previa ni error. Se pueden
silenciar (todos o por trabajo); silenciar no oculta nada de la consola, solo los avisos.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time

BUCKETS = ("needs_approval", "failed", "running", "done")
STATES = ("working", "needs_input", "idle", "completed", "failed", "stopped")      # CC-10: vocabulario de la vista de agentes
IDLE_S = 120.0                                                                      # sin eventos nuevos durante este tiempo = en reposo
_SEEN: dict[str, tuple[int, float]] = {}                                            # job id → (nº de eventos, cuándo cambió)
PRIORITY = {"needs_approval": 1, "failed": 2, "running": 3, "done": 4}
_MUTE_LOCK = threading.Lock()


def fingerprint(name: str, args) -> str:
    raw = json.dumps({"tool": str(name or ""), "args": args if args is not None else {}}, sort_keys=True, ensure_ascii=False,
                     default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def bucket(status: str, pending: int = 0) -> str:
    if status == "waiting_approval" or pending:
        return "needs_approval"
    if status in ("error", "interrupted"):
        return "failed"
    if status == "running":
        return "running"
    return "done"                                       # done | cancelled


def state_of(status: str, pending: int = 0, idle: bool = False) -> str:
    """working | needs_input | idle | completed | failed | stopped. `stopped` = cancelada por la persona o interrumpida al cerrar."""
    if status == "waiting_approval" or pending:
        return "needs_input"
    if status == "error":
        return "failed"
    if status in ("cancelled", "interrupted"):
        return "stopped"
    if status == "running":
        return "idle" if idle else "working"
    return "completed"


def _idle(job, now: float) -> bool:
    n = len(getattr(job, "events", []) or [])
    seen = _SEEN.get(job.id)
    if seen is None or seen[0] != n:
        _SEEN[job.id] = (n, now)
        if len(_SEEN) > 500:
            _SEEN.pop(next(iter(_SEEN)))
        return False
    return now - seen[1] >= IDLE_S


def _pending(job) -> list[dict]:
    """Peticiones de aprobación AÚN pendientes del trabajo, con su huella (de lo que se mostró: el evento `approval`)."""
    ids = set(getattr(job, "pending", {}) or {})
    out = []
    for ev in getattr(job, "events", []) or []:
        if ev.get("type") == "approval" and ev.get("id") in ids:
            out.append({"id": ev.get("id"), "tool": ev.get("name"), "preview": str(ev.get("preview") or "")[:600],
                        "reason": str(ev.get("reason") or "")[:300], "fingerprint": fingerprint(ev.get("name"), ev.get("args"))})
    return out


def _tokens(job) -> dict:
    evs = [e for e in getattr(job, "events", []) or [] if e.get("type") == "usage"]
    if not evs:
        return {"value": None, "source": "unknown"}
    n = sum(int(e.get("prompt_eval_count") or 0) + int(e.get("eval_count") or 0) for e in evs)
    return {"value": n, "source": "measured"}


def _cost(meta: dict) -> dict:
    c = (meta or {}).get("cost") if isinstance(meta, dict) else None
    if isinstance(c, dict) and isinstance(c.get("value"), (int, float)) and c.get("source") == "measured":
        return {"value": float(c["value"]), "currency": str(c.get("currency") or "")[:8], "source": "measured"}
    return {"value": None, "currency": None, "source": "unknown"}


def _item_live(job, now: float) -> dict:
    from app.agent.jobs import summarize
    s = summarize(job)
    end = getattr(job, "ended", None)
    pend = _pending(job)
    b = bucket(job.status, len(pend))
    return {"id": job.id, "bucket": b, "status": job.status, "state": state_of(job.status, len(pend), _idle(job, now)),
            "origin": str(s.get("conv") or ""), "title": s["title"], "incognito": s["incognito"],
            "elapsed_s": {"value": round((end or now) - job.created, 1), "source": "measured", "final": end is not None},
            "tokens": _tokens(job), "cost": _cost(getattr(job, "meta", {})), "pending": pend,
            "error": s["error"], "trace": f"/api/agent/jobs/{job.id}", "live": True, "created": job.created}


def _item_past(d: dict) -> dict:
    end = d.get("ended")
    b = bucket(str(d.get("status") or ""), int(d.get("pending_approvals") or 0))
    return {"id": d.get("id"), "bucket": b, "status": d.get("status"), "state": state_of(str(d.get("status") or ""), int(d.get("pending_approvals") or 0)),
            "origin": str(d.get("conv") or ""), "title": d.get("title") or "", "incognito": False,
            "elapsed_s": ({"value": round(end - d.get("created", end), 1), "source": "measured", "final": True} if end
                          else {"value": None, "source": "unknown", "final": True}),
            "tokens": {"value": None, "source": "unknown"}, "cost": {"value": None, "currency": None, "source": "unknown"},
            "pending": [], "error": d.get("error"), "trace": None, "live": False, "created": d.get("created", 0)}


def parse_query(q: str) -> dict:
    """Filtros de la consola. `s:estado` (working|needs_input|idle|completed|failed|stopped; también `blocked`=needs_input),
    `a:sí|no` (necesita atención: needs_input o failed), `n:texto` (en el título/nombre), `o:texto` (en el origen: chat, carpeta o proyecto).
    Lo demás son palabras libres que buscan en el título. Varios `s:` se suman (o); filtros distintos se combinan con y."""
    f: dict = {"s": [], "a": None, "n": [], "o": [], "free": []}
    for tok in (q or "").split():
        k, _, v = tok.partition(":")
        k = k.lower()
        if v and k in ("s", "a", "n", "o"):
            if k == "s":
                f["s"].append({"blocked": "needs_input", "running": "working", "done": "completed", "error": "failed"}.get(v.lower(), v.lower()))
            elif k == "a":
                f["a"] = v.lower() in ("1", "y", "yes", "si", "sí", "true", "s")
            else:
                f[k].append(v.lower())
        else:
            f["free"].append(tok.lower())
    return f


def filter_items(items: list[dict], q: str) -> list[dict]:
    f = parse_query(q)
    out = []
    for i in items:
        title, origin = str(i.get("title") or "").lower(), str(i.get("origin") or "").lower()
        if f["s"] and i.get("state") not in f["s"]:
            continue
        if f["a"] is not None and (i.get("state") in ("needs_input", "failed")) != f["a"]:
            continue
        if any(x not in title for x in f["n"]) or any(x not in origin for x in f["o"]) or any(x not in title for x in f["free"]):
            continue
        out.append(i)
    return out


def group_by_origin(items: list[dict]) -> list[dict]:
    g: dict[str, list[dict]] = {}
    for i in items:
        g.setdefault(i.get("origin") or "", []).append(i)
    return [{"origin": k, "count": len(v), "needs_attention": sum(1 for x in v if x["state"] in ("needs_input", "failed")),
             "ids": [x["id"] for x in v]} for k, v in sorted(g.items(), key=lambda kv: (-sum(1 for x in kv[1] if x["state"] == "needs_input"), kv[0]))]


def build(jm, mute: dict | None = None, now: float | None = None, query: str = "", group: str = "") -> dict:
    now = time.time() if now is None else now
    live = dict(getattr(jm, "_jobs", {}) or {})
    items = [_item_live(j, now) for j in live.values()]
    for d in (getattr(jm, "_past", {}) or {}).values():
        if d.get("id") not in live:
            items.append(_item_past(d))
    items.sort(key=lambda i: (PRIORITY[i["bucket"]], -float(i.get("created") or 0)))
    counts = {b: sum(1 for i in items if i["bucket"] == b) for b in BUCKETS}
    states = {st: sum(1 for i in items if i["state"] == st) for st in STATES}
    if query:
        items = filter_items(items, query)
    mute = mute or {}
    notifs = []
    if not mute.get("all"):
        for i in items:
            if i["bucket"] in ("needs_approval", "failed") and i["id"] not in set(mute.get("jobs") or []):
                notifs.append({"job": i["id"], "kind": i["bucket"], "priority": "high" if i["bucket"] == "needs_approval" else "normal",
                               "tool": (i["pending"][0]["tool"] if i["pending"] else None)})
    out = {"counts": counts, "states": states, "items": items, "notifications": notifs,
           "muted": {"all": bool(mute.get("all")), "jobs": list(mute.get("jobs") or [])}}
    if query:
        out["query"] = query
    if group == "origin":
        out["groups"] = group_by_origin(items)
    return out


# ── peek y respuesta (CC-10) ────────────────────────────────────────────────────────────────────
PEEK_EVENTS = 8
MAX_REPLY = 2000


def peek(jm, job_id: str) -> dict | None:
    """Mirar un trabajo sin abrirlo: estado, última respuesta (recortada), últimas herramientas y preguntas pendientes con su huella.
    Todo es DATO del agente (no órdenes); en incógnito solo metadatos (nunca texto ni argumentos)."""
    job = jm.get(job_id) if jm is not None else None
    if job is None:
        return None
    incog = bool((getattr(job, "meta", {}) or {}).get("incognito"))
    evs = [e for e in getattr(job, "events", []) or [] if e.get("type") != "assistant_delta"]
    pend = _pending(job)
    last_text = next((str(e.get("text") or "") for e in reversed(evs) if e.get("type") == "assistant" and e.get("text")), "")
    tools = [{"name": e.get("name"), "ok": bool(e.get("ok"))} for e in evs if e.get("type") == "tool"][-PEEK_EVENTS:]
    if incog:
        last_text, pend = "", [{"id": p["id"], "tool": p["tool"], "fingerprint": p["fingerprint"], "preview": "", "reason": ""} for p in pend]
    state = state_of(job.status, len(pend))
    return {"id": job.id, "state": state, "status": job.status, "incognito": incog, "last_text": last_text[:1500], "recent_tools": tools,
            "pending": pend, "events": len(evs), "trace": f"/api/agent/jobs/{job.id}", "can_reply": job.status in ("running", "waiting_approval")}


def reply(jm, job_id: str, text: str) -> str:
    """Respuesta rápida en texto a un trabajo en curso: entra como `add_context` del buzón (se aplica en el siguiente punto seguro del bucle).
    NUNCA aprueba nada ni concede permisos: aprobar sigue siendo `approve` con la huella exacta. Devuelve ok | not_found | not_active | empty | too_long | no_mailbox."""
    job = jm.get(job_id) if jm is not None else None
    if job is None:
        return "not_found"
    if job.status not in ("running", "waiting_approval"):
        return "not_active"
    t = str(text or "").strip()
    if not t:
        return "empty"
    if len(t) > MAX_REPLY:
        return "too_long"
    from app.core.runs.mailbox_registry import mailbox_for
    mb = mailbox_for(job.id, incognito=bool((getattr(job, "meta", {}) or {}).get("incognito")))
    if mb is None:
        return "no_mailbox"
    mb.post("add_context", t, run_id=job.id)
    return "ok"


# ── silencio de avisos (preferencia local) ─────────────────────────────────────────────────────────
def _mute_path():
    from app.platform_support import paths
    return paths.data_dir() / "console_mute.json"


def load_mute() -> dict:
    try:
        d = json.loads(_mute_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def set_mute(all_: bool | None = None, job: str | None = None, muted: bool = True) -> dict:
    from app.platform_support.fsutil import atomic_write_json
    with _MUTE_LOCK:
        d = load_mute()
        if all_ is not None:
            d["all"] = bool(all_)
        if job:
            js = [j for j in (d.get("jobs") or []) if j != job]
            if muted:
                js.append(job)
            d["jobs"] = js[-200:]
        atomic_write_json(_mute_path(), d)
        return d


def approve(jm, job_id: str, req_id: str, allow: bool, fp: str) -> str:
    """Aprueba/deniega con huella. Devuelve "ok" | "not_found" | "fingerprint". Alcance: siempre «una vez»."""
    job = jm.get(job_id) if jm is not None else None
    if job is None:
        return "not_found"
    p = next((x for x in _pending(job) if x["id"] == req_id), None)
    if p is None:
        return "not_found"
    if not isinstance(fp, str) or not fp or not hmac_eq(fp, p["fingerprint"]):
        return "fingerprint"
    return "ok" if jm.approve(job_id, req_id, bool(allow), scope="once", note="") else "not_found"


def hmac_eq(a: str, b: str) -> bool:
    import hmac
    return hmac.compare_digest(a.encode(), b.encode())
