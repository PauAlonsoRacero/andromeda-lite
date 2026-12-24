"""provenance.py — procedencia de artefactos.

ART2-024 (paneles de datos): estado y antigüedad por widget, y fuentes MCP con perfil + huella + aprobación POR HERRAMIENTA.
  · Una fuente MCP solo se consulta si hay aprobación registrada de la persona (`approved_by == "user"`), con un perfil de herramientas conocido, y
    la huella de la herramienta VIVA coincide con la aprobada (misma huella SHA-256 que `mcp/fingerprint.py`). Huella cambiada → NO se consulta
    (el ejecutor ni se invoca) hasta reaprobar viendo la diferencia.
  · Actualizar nunca amplía permisos: la aprobación no cambia sola, ni al refrescar ni al reaprobar otra herramienta.
ART2-030 (ramas): sidecar `provenance.json` por artefacto con de dónde viene (bifurcación) y qué ramas derivó.
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import time

from app.data.version_store import atomic_write

STALE_AFTER_S = 24 * 3600
_SID = re.compile(r"^[A-Za-z0-9_-]{1,24}$")
_SERVER = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")


class ProvenanceError(ValueError):
    pass


def _parse_ts(v) -> float | None:
    try:
        return _dt.datetime.fromisoformat(str(v)).timestamp()
    except (TypeError, ValueError):
        return None


def widget_status(row: dict, now: float | None = None, max_age: int = STALE_AFTER_S) -> dict:
    """Estado de un widget a partir de su fila en `data_cache.json`: ok | error | stale | never, con antigüedad y procedencia visibles."""
    now = time.time() if now is None else now
    ts = _parse_ts(row.get("updated_at"))
    age = None if ts is None else max(0, int(now - ts))
    state = "error" if row.get("error") else ("never" if ts is None else ("stale" if age is not None and age > max_age else "ok"))
    return {"id": row.get("id"), "title": row.get("title", ""), "kind": row.get("kind"), "query": row.get("query") or row.get("sql", ""),
            "source": row.get("source", ""), "source_kind": "mcp" if str(row.get("source", "")).startswith("mcp:") else "file",
            "updated_at": row.get("updated_at"), "age_seconds": age, "state": state, "error": row.get("error")}


def panel_status(content: dict, cache: dict | None, now: float | None = None, max_age: int = STALE_AFTER_S) -> dict:
    """Un widget por cada widget declarado (también los aún no calculados) en el orden del panel."""
    by_id = {w.get("id"): w for w in (cache or {}).get("widgets", [])}
    out = []
    for w in content.get("widgets", []):
        row = by_id.get(w["id"]) or {"id": w["id"], "title": w.get("title", ""), "kind": w.get("kind"), "query": w.get("sql"), "source": content.get("source", "")}
        out.append(widget_status({**row, "title": row.get("title") or w.get("title", ""), "query": w.get("sql") or row.get("query")}, now, max_age))
    return {"updated_at": (cache or {}).get("updated_at"), "widgets": out, "stale": sum(1 for x in out if x["state"] in ("stale", "never")), "errors": sum(1 for x in out if x["state"] == "error")}


def tool_fp(tool) -> str:
    """Huella de una herramienta viva (objeto con name, description, input_schema): la misma que usa el almacén MCP."""
    from app.security.tool_fingerprint import FingerprintStore
    return FingerprintStore.entry_fp(tool)


class McpSources:
    """Aprobaciones de fuentes MCP de UN artefacto en `<artefacto>/data_sources.json`: {sid: {server, tool, fp, profile, approved_by, ts}}."""

    def __init__(self, store, aid: str):
        self.store, self.aid = store, aid

    def _file(self):
        self.store.get(self.aid)                                                                   # valida el id
        return self.store._d(self.aid) / "data_sources.json"                                       # noqa: SLF001

    def _load(self) -> dict:
        try:
            d = json.loads(self._file().read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def approve(self, sid: str, server: str, tool, profile: str, *, approved_by: str = "") -> dict:
        """Aprobación EXPLÍCITA de la persona (la ruta de la UI pasa approved_by='user'; el agente no tiene vía para llamarla)."""
        from app.agent.permissions import PROFILES
        if approved_by != "user":
            raise ProvenanceError("una fuente MCP solo la aprueba la persona")
        if not _SID.match(str(sid or "")) or not _SERVER.match(str(server or "")):
            raise ProvenanceError("id de fuente o servidor no válidos")
        if profile not in PROFILES:
            raise ProvenanceError(f"perfil de herramientas desconocido (usa: {', '.join(PROFILES)})")
        fp = tool_fp(tool)
        if not fp:
            raise ProvenanceError("la herramienta no se puede verificar (definición demasiado grande)")
        data = self._load()
        data[sid] = {"server": server, "tool": tool.name, "fp": fp, "profile": profile, "approved_by": "user", "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        atomic_write(self._file(), json.dumps(data, ensure_ascii=False).encode("utf-8"))
        return {k: v for k, v in data[sid].items()}

    def revoke(self, sid: str) -> bool:
        data = self._load()
        if sid not in data:
            return False
        del data[sid]
        atomic_write(self._file(), json.dumps(data, ensure_ascii=False).encode("utf-8"))
        return True

    def check(self, sid: str, server: str, live_tool, profile: str) -> dict:
        rec = self._load().get(sid)
        if not rec or rec.get("approved_by") != "user":
            return {"allowed": False, "state": "unapproved", "reason": "fuente sin aprobar"}
        if rec.get("server") != server or rec.get("tool") != getattr(live_tool, "name", None):
            return {"allowed": False, "state": "changed", "reason": "la fuente apunta a otra herramienta que la aprobada"}
        if rec.get("profile") != profile:
            return {"allowed": False, "state": "profile", "reason": f"se aprobó con el perfil «{rec.get('profile')}»"}
        if tool_fp(live_tool) != rec.get("fp"):
            return {"allowed": False, "state": "changed", "reason": "la definición de la herramienta cambió desde que la aprobaste: reapruébala viendo la diferencia"}
        return {"allowed": True, "state": "approved", "reason": ""}

    def query(self, sid: str, server: str, live_tool, profile: str, runner, args: dict | None = None) -> dict:
        """Ejecuta `runner(args)` SOLO si la puerta lo permite; si no, el ejecutor no se invoca."""
        gate = self.check(sid, server, live_tool, profile)
        if not gate["allowed"]:
            return {"ok": False, "queried": False, **gate}
        try:
            return {"ok": True, "queried": True, "result": runner(dict(args or {})), **gate}
        except Exception as exc:                                                                   # noqa: BLE001 — el error de la fuente se informa, no tumba el panel
            return {"ok": False, "queried": True, "state": "error", "reason": f"{type(exc).__name__}: {str(exc)[:160]}", "allowed": True}


def mcp_rows(text: str, max_rows: int = 200, max_cols: int = 25) -> dict:
    """Resultado de texto de una herramienta MCP → {columns, data, truncated}. Admite una lista de objetos o {columns, rows}. Otra cosa = error."""
    try:
        d = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise ProvenanceError("la fuente MCP no devolvió JSON tabular") from exc
    if isinstance(d, dict) and isinstance(d.get("columns"), list) and isinstance(d.get("rows"), list):
        cols, rows = [str(c) for c in d["columns"]][:max_cols], [r for r in d["rows"] if isinstance(r, list)]
        data = [r[:max_cols] for r in rows]
    elif isinstance(d, list) and d and all(isinstance(r, dict) for r in d):
        cols = [str(k) for k in d[0]][:max_cols]
        data = [[r.get(c) for c in cols] for r in d]
    else:
        raise ProvenanceError("la fuente MCP no devolvió una tabla (lista de objetos o {columns, rows})")
    return {"columns": cols, "data": data[:max_rows], "truncated": len(data) > max_rows}


def make_mcp_query(store, aid: str, find_tool, call):
    """Ejecutor de refresco para `kinds.data.refresh(mcp_query=…)`. REUTILIZA la puerta de `McpSources` (aprobación explícita de la persona,
    huella de la herramienta, perfil) y el gestor MCP del motor (`call` = función síncrona (servidor, herramienta, args) → texto; el llamador
    decide cómo cruza al bucle de eventos y por la pasarela con su auditoría). Si la puerta dice no, `call` NO se invoca."""
    src = McpSources(store, aid)

    def query(source: str, widget: dict) -> dict:
        sid = source[4:] if source.startswith("mcp:") else source
        rec = src._load().get(sid)                                                                 # noqa: SLF001
        if not rec:
            raise ProvenanceError("fuente MCP sin aprobar")
        live = find_tool(rec["server"], rec["tool"])
        if live is None:
            raise ProvenanceError("esa herramienta MCP no está disponible ahora")
        res = src.query(sid, rec["server"], live, rec["profile"], lambda a: call(rec["server"], rec["tool"], a), {"query": widget["sql"]})
        if not res.get("queried"):
            raise ProvenanceError(res.get("reason") or "fuente MCP no permitida")
        if not res.get("ok"):
            raise ProvenanceError(res.get("reason") or "error de la fuente MCP")
        return mcp_rows(res["result"])
    return query


# ── ramas (ART2-030) ──
def read(store, aid: str) -> dict:
    f = store._d(aid) / "provenance.json"                                                          # noqa: SLF001
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def write(store, aid: str, data: dict) -> None:
    atomic_write(store._d(aid) / "provenance.json", json.dumps(data, ensure_ascii=False).encode("utf-8"))      # noqa: SLF001
