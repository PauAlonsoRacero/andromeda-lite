"""core/statusline.py — CC-17: configuración de la línea de estado y desglose de uso por componente.

Línea de estado: la persona elige QUÉ segmentos ver (modelo, modo, contexto, velocidad, memoria, tiempo) en `<datos>/statusline.json`.
Claude Code permite que la línea de estado sea un guion del usuario; Andromeda NO ejecuta nada: solo una lista blanca de segmentos
integrados (un archivo de usuario no puede ejecutar código ni conceder permisos). Los valores los calcula la interfaz con sus señales
reactivas, así que cambiar de modelo o de modo se refleja al instante (no pasa por el servidor).

Desglose de uso (`/usage`): por componente — herramientas integradas, servidores MCP, skills, subagentes y modelos — a partir de lo que
YA se mide (`agent_spans.db`: llamadas, errores, duración y tokens por paso; `skill_usage.json`: activaciones). Lo que no se mide se
dice `null` (nunca 0 inventado): los tokens de una herramienta no existen (los gasta el modelo), y la memoria por componente no se
puede atribuir: solo se da la del proceso y la de los modelos cargados (la aporta quien llama).
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

FILE = "statusline.json"
SEGMENTS = ("model", "mode", "context", "speed", "memory", "session_time")
DEFAULT_SEGMENTS = ["model", "mode", "context", "speed"]
MAX_SEPARATOR = 6
_SUBAGENT = {"subagent_run", "explore", "spawn_agent", "delegate", "subtask"}
_SKILL = {"use_skill", "load_skill", "skill"}


def default_config() -> dict:
    return {"version": 1, "segments": list(DEFAULT_SEGMENTS), "separator": " · "}


def validate_config(raw) -> tuple[dict, list[dict]]:
    """(config limpia, rechazos). Un segmento desconocido se descarta y se muestra; nada se ejecuta nunca."""
    rej: list[dict] = []
    cfg = default_config()
    if not isinstance(raw, dict):
        return cfg, [{"field": "root", "reason": "no es un objeto"}]
    segs = raw.get("segments")
    if segs is not None:
        if not isinstance(segs, list):
            rej.append({"field": "segments", "reason": "debe ser una lista"})
        else:
            ok: list[str] = []
            for s in segs[:20]:
                if isinstance(s, str) and s in SEGMENTS:
                    if s not in ok:
                        ok.append(s)
                else:
                    rej.append({"field": "segments", "value": str(s)[:40], "reason": "segmento no permitido (solo integrados; no se ejecutan guiones)"})
            cfg["segments"] = ok or list(DEFAULT_SEGMENTS)
    sep = raw.get("separator")
    if sep is not None:
        if isinstance(sep, str) and 0 < len(sep) <= MAX_SEPARATOR and sep.isprintable():
            cfg["separator"] = sep
        else:
            rej.append({"field": "separator", "reason": "texto corto imprimible"})
    for k in raw:
        if k not in ("version", "segments", "separator"):
            rej.append({"field": str(k)[:40], "reason": "campo desconocido (ignorado)"})
    return cfg, rej


def load_config(data_dir: Path) -> dict:
    f = Path(data_dir) / FILE
    try:
        if f.is_file() and not f.is_symlink() and f.stat().st_size <= 4096:
            cfg, rej = validate_config(json.loads(f.read_text(encoding="utf-8")))
            return {**cfg, "rejected": rej}
    except (OSError, ValueError):
        return {**default_config(), "rejected": [{"field": "file", "reason": "ilegible"}]}
    return {**default_config(), "rejected": []}


def save_config(data_dir: Path, raw) -> dict:
    from app.platform_support.fsutil import atomic_write_json
    cfg, rej = validate_config(raw)
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    atomic_write_json(Path(data_dir) / FILE, cfg, ensure_ascii=False, indent=1)
    return {**cfg, "rejected": rej}


def classify(name: str, kind: str = "tool") -> tuple[str, str]:
    """(tipo de componente, id): mcp:<servidor> · skill · subagent · builtin:<herramienta> · model:<modelo>."""
    n = str(name or "")
    if kind != "tool":
        return "model", n or "?"
    m = re.match(r"^mcp__([a-z0-9_-]+?)__", n)
    if m:
        return "mcp", m.group(1)
    if n in _SKILL:
        return "skill", n
    if n in _SUBAGENT:
        return "subagent", n
    return "builtin", n


def _pct(vals: list[float], p: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    return round(s[min(len(s) - 1, int(round(p * (len(s) - 1))))], 1)


def breakdown(spans_db: Path, skill_usage: dict | None, *, since: float, process_rss: int | None = None, loaded_models: list[dict] | None = None) -> dict:
    """Uso por componente desde el almacén de pasos del agente. Solo lectura. Lo no medido es None."""
    comps: dict[tuple[str, str], dict] = {}
    totals = {"runs": 0, "tokens_in": None, "tokens_out": None, "ms": None}
    if Path(spans_db).exists():
        from app.metrics.agent_spans import AgentSpanStore
        c = AgentSpanStore(spans_db)._conn()
        try:
            totals["runs"] = c.execute("SELECT COUNT(*) FROM agent_runs WHERE ts>=?", (since,)).fetchone()[0]
            for r in c.execute("SELECT s.kind AS kind, s.name AS name, s.ms AS ms, s.ok AS ok, s.denied AS denied, s.tokens_in AS ti, s.tokens_out AS tout "
                               "FROM agent_spans s JOIN agent_runs r ON r.id=s.run_id WHERE r.ts>=? LIMIT 200000", (since,)):
                key = classify(r["name"], r["kind"])
                e = comps.setdefault(key, {"calls": 0, "errors": 0, "denied": 0, "ms": [], "tokens_in": None, "tokens_out": None})
                if r["denied"]:
                    e["denied"] += 1
                    continue
                e["calls"] += 1
                e["errors"] += 0 if r["ok"] else 1
                if r["ms"] is not None:
                    e["ms"].append(float(r["ms"]))
                for src, dst in (("ti", "tokens_in"), ("tout", "tokens_out")):
                    if r[src] is not None:
                        e[dst] = (e[dst] or 0) + int(r[src])
        finally:
            c.close()
    out = []
    for (kind, ident), e in comps.items():
        ms = e["ms"]
        out.append({"kind": kind, "id": ident, "calls": e["calls"], "errors": e["errors"], "denied": e["denied"],
                    "ms_total": round(sum(ms), 1) if ms else None, "ms_p95": _pct(ms, .95),
                    "tokens_in": e["tokens_in"], "tokens_out": e["tokens_out"], "memory_bytes": None})
    skills = (skill_usage or {}).get("skills") if isinstance(skill_usage, dict) else None
    for sid, s in sorted((skills or {}).items()):
        if isinstance(s, dict):
            out.append({"kind": "skill_use", "id": str(sid)[:80], "calls": int(s.get("activations") or 0), "errors": int(s.get("fail") or 0),
                        "denied": 0, "ms_total": None, "ms_p95": None, "tokens_in": None, "tokens_out": None, "memory_bytes": None})
    out.sort(key=lambda x: (-(x["ms_total"] or 0), -x["calls"], x["kind"], x["id"]))
    mt = [x for x in out if x["kind"] == "model"]
    if mt:
        totals["tokens_in"] = sum(x["tokens_in"] or 0 for x in mt) if any(x["tokens_in"] is not None for x in mt) else None
        totals["tokens_out"] = sum(x["tokens_out"] or 0 for x in mt) if any(x["tokens_out"] is not None for x in mt) else None
        totals["ms"] = round(sum(x["ms_total"] or 0 for x in mt), 1)
    return {"since": since, "generated_at": time.time(), "components": out[:200], "totals": totals,
            "memory": {"process_rss": process_rss, "loaded_models": loaded_models, "per_component": None,
                       "note": "la memoria no se puede atribuir a un componente: solo la del proceso y la de los modelos cargados"}}
