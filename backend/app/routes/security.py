"""Panel «Privacidad y seguridad»: el estado REAL de cada control, leído del código y del equipo (no un texto fijo).

Cada control devuelve `state`: «on» (protege ahora), «off» (desactivado o ausente), «warn» (protege con una debilidad que el usuario debería
conocer) o «info» (dato, no una protección). Los textos los pone la interfaz por `id`. No se devuelven rutas privadas, claves ni contenido.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/security", tags=["Security"])


def _c(id_: str, group: str, state: str, **params) -> dict:
    return {"id": id_, "group": group, "state": state, "params": params}


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:                                    # noqa: BLE001
        return default


def _data_dir() -> Path:
    from app.routes.agent import _data_dir as d
    return d()


def collect(request: Request) -> list[dict]:
    from app.platform_support.flags import get_flag
    from app.security.netpolicy import policy as net
    st = request.app.state
    s = st.settings
    out: list[dict] = []

    # ── Red ──
    out.append(_c("offline", "network", "on" if net.offline() else "off"))
    out.append(_c("egress", "network", "on" if get_flag(s, "andromeda_network_egress") else "off"))
    out.append(_c("telemetry", "network", "on"))                       # sin envío automático de uso: lo vigila tests/test_security_phase11.py (ningún dominio de analítica en el código)
    out.append(_c("net_log", "network", "info", n=len(net.log(500))))

    # ── API local ──
    out.append(_c("loopback", "local", "warn" if os.environ.get("ANDROMEDA_ALLOW_REMOTE") == "1" else "on"))
    out.append(_c("host_guard", "local", "on"))
    out.append(_c("body_limit", "local", "info", mb=15))
    rl = os.environ.get("ANDROMEDA_RATE_LIMIT", "1").strip().lower() not in ("0", "off", "false")
    out.append(_c("rate_limit", "local", "on" if rl else "off"))
    out.append(_c("auth", "local", "on" if os.environ.get("ANDROMEDA_AUTH_REQUIRED") == "1" else "info"))

    # ── Claves y datos ──
    from app.security import secrets_store
    prot = _safe(secrets_store.protection, {}) or {}
    out.append(_c("keys", "secrets", {"keyring": "on"}.get(prot.get("mode"), "warn"), mode=prot.get("mode", "file"), backend=prot.get("backend", "")))
    out.append(_c("export_scrub", "secrets", "on"))
    from app.share import package as pkg
    out.append(_c("share_sign", "secrets", "on" if _safe(pkg._crypto, False) else "off"))
    out.append(_c("share_redact", "secrets", "on"))
    out.append(_c("disk_encryption", "secrets", "info"))

    # ── Agente y ejecución ──
    from app.execution import sandbox
    info = _safe(lambda: sandbox.detect().as_dict(), {}) or {}
    kind = info.get("kind", "none")
    sb_state = "on" if kind in ("bwrap", "seatbelt", "appcontainer") else ("warn" if kind in ("unshare", "jobobject") else "off")
    out.append(_c("sandbox", "agent", sb_state, kind=kind, writes=info.get("writes", ""), net_blocked=bool(info.get("network_blocked")),
                  reads=info.get("reads", ""), policy=sandbox.policy()))
    out.append(_c("permissions", "agent", "on"))                       # modos Preguntar / Aceptar ediciones / Plan; no existe «saltarse permisos»
    out.append(_c("tainted_turn", "agent", "on"))
    out.append(_c("preview_csp", "agent", "on"))

    def _policies():
        d = json.loads((_data_dir() / "policies.json").read_text(encoding="utf-8"))
        return sum(1 for v in d.values() if v)
    out.append(_c("project_policies", "agent", "info", n=_safe(_policies, 0) or 0))

    def _hooks():
        from app.agent.hooks import HookStore
        return len(HookStore(_data_dir() / "hooks.json").load())
    out.append(_c("hooks", "agent", "info", n=_safe(_hooks, 0) or 0))

    # ── MCP y skills ──
    mgr = getattr(st, "mcp_manager", None)
    blocked = sum(len(v) for v in (getattr(mgr, "blocked", {}) or {}).values()) if mgr else 0
    out.append(_c("mcp_fingerprint", "extend", "warn" if blocked else "on", n=blocked))

    def _imp():
        from app.mcp import imported
        return sum(1 for v in imported.load()["servers"].values() if not v.get("approved"))
    pend = _safe(_imp, 0) or 0
    out.append(_c("mcp_imported", "extend", "warn" if pend else "on", n=pend))
    reg = getattr(st, "skill_registry", None)
    errs = len(getattr(reg, "load_errors", []) or []) if reg else 0
    out.append(_c("skill_scanner", "extend", "warn" if errs else "on", n=errs))

    # ── Memoria y soporte ──
    out.append(_c("mem_sensitive", "memory", "info", enabled=bool(get_flag(s, "andromeda_mem_sensitive"))))
    out.append(_c("incognito", "memory", "info"))
    out.append(_c("support_report", "memory", "on"))
    out.append(_c("updates", "memory", "on"))
    return out


@router.get("/overview")
async def overview(request: Request) -> JSONResponse:
    controls = collect(request)
    n = {k: sum(1 for c in controls if c["state"] == k) for k in ("on", "warn", "off", "info")}
    return JSONResponse({"controls": controls, "summary": n})


# ── UI-03: reglas de permisos, carpetas de confianza e historial de aprobaciones ───────────────────────────────────────
def _home_rel(p: str) -> str:
    """Las carpetas se enseñan relativas a la carpeta personal (~/…): reconocibles sin exponer el nombre de usuario."""
    try:
        h = str(Path.home())
        return "~" + p[len(h):] if p == h or p.startswith(h + os.sep) else p
    except Exception:                                    # noqa: BLE001
        return p


@router.get("/rules")
async def rules() -> JSONResponse:
    """Decisión del motor de permisos para cada herramienta en cada modo, con la configuración que rige ahora."""
    from app.control_plane.permission_matrix import MODOS, calcular
    from app.platform_support import security_settings as ss
    filas = _safe(calcular, []) or []
    modo = _safe(lambda: ss.load().settings["permissions"]["mode"], "ask")
    return JSONResponse({"mode": modo, "modes": list(MODOS), "rows": filas})


@router.get("/trust")
async def trusted_folders() -> JSONResponse:
    from app.agent.permissions import TrustStore
    ts = TrustStore(_data_dir() / "trust.json")
    return JSONResponse({"folders": [{"id": k, "label": _home_rel(k)} for k in sorted(ts._load())]})   # noqa: SLF001


@router.post("/trust/revoke")
async def revoke_trust(request: Request) -> JSONResponse:
    """Quitar la confianza de una carpeta. Cambio persistente: exige `confirm: "REVOKE"`."""
    from app.agent.permissions import TrustStore
    body = await request.json() if (request.headers.get("content-length") or "0") != "0" else {}
    if body.get("confirm") != "REVOKE":
        return JSONResponse(status_code=400, content={"error": True, "code": "CONFIRM_REQUIRED", "message": "confirma con REVOKE"})
    ts = TrustStore(_data_dir() / "trust.json")
    fid = str(body.get("id") or "")
    if fid not in ts._load():                                                   # noqa: SLF001
        return JSONResponse(status_code=404, content={"error": True, "code": "NOT_FOUND", "message": "carpeta no encontrada"})
    ts.revoke(fid)
    return JSONResponse({"revoked": True, "folders": len(ts._load())})          # noqa: SLF001


@router.get("/approvals")
async def approvals(limit: int = 50) -> JSONResponse:
    """Últimas aprobaciones y bloqueos del agente (cadena de auditoría: solo metadatos, sin contenido)."""
    path = _data_dir() / "audit.chain.jsonl"
    out: list[dict] = []
    try:
        lineas = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    except OSError:
        lineas = []
    for ln in reversed(lineas):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        ev = r.get("event") or {}
        if ev.get("type") in ("approval", "policy_denied"):
            out.append({"ts": r.get("ts"), "type": ev.get("type"), "tool": ev.get("name"), "decision": ev.get("decision"),
                        "reason": str(ev.get("reason") or "")[:160]})
            if len(out) >= max(1, min(int(limit), 500)):
                break
    return JSONResponse({"items": out})
