"""core/installed_cost.py — AD4 IN-07: coste en contexto y uso de lo instalado. Solo LECTURA.

Por cada plugin instalado (incluidos y del usuario) devuelve:
  · `tokens_always` — tokens que sus skills añaden al PROMPT INICIAL de cada petición ahora mismo (las líneas del índice que el modelo
    puede lanzar, `skills.curation.index_line`; 0 si el plugin está desactivado) y `tokens_if_enabled` (lo que añadiría activado);
  · `tokens_on_demand` — cuerpos de skill que solo se cargan al activarse; `tokens_mcp` — esquemas de herramientas de sus conectores
    si se conocen (si no, `None`: no se inventa);
  · `last_used` — la última activación de cualquiera de sus skills (de `skill_usage.json`); `None` + `usage_known=False` si no hay datos;
    «sin uso» solo se afirma con datos de uso (`UNUSED_DAYS`, igual que `instruction_audit`).
Los tokens son estimaciones ceil(caracteres/4) sobre el TEXTO REAL que se anuncia al modelo (`basis`), la misma regla del índice.
`verify_reduction` lo contrasta con el prompt inicial real: construye el registro con y sin el plugin y compara `metadata_block`.
Acciones: desactivar = `POST /api/plugins/{id}` {enabled:false} (existente); desinstalar = plan de `install_tx.uninstall(dry_run=True)`
(N1; si el módulo no existe, `plan_available=False`). Nada se aplica aquí."""
from __future__ import annotations

import math
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from app import plugins as pl

BASIS = "estimación ceil(caracteres/4) sobre el texto real anunciado al modelo"
UNUSED_DAYS = 30


def _est(text: str) -> int:
    return math.ceil(len(text or "") / 4)


def _registry(extra: list[tuple], empty: Path):
    from app.skills.loader import SkillRegistry
    return SkillRegistry(empty, None, extra_dirs=extra)


# Caché del registro (construirlo con ~100 plugins cuesta ~2,5 s): clave = dirs + (ruta, mtime_ns, tamaño) de cada fichero bajo ellos.
# Cualquier alta/baja/edición cambia la firma → se reconstruye; el resultado es solo de lectura. Máx. _CACHE_MAX entradas.
_CACHE_MAX = 6
_reg_cache: dict[tuple, Any] = {}
_reg_lock = threading.Lock()


def _signature(dirs: list[tuple]) -> tuple:
    sig: list[tuple] = []
    stack = [str(d[0]) for d in dirs]
    for root in stack:
        todo = [root]
        while todo:
            cur = todo.pop()
            try:
                with os.scandir(cur) as it:
                    for e in it:
                        if e.is_dir(follow_symlinks=False):
                            todo.append(e.path)
                        else:
                            st = e.stat(follow_symlinks=False)
                            sig.append((e.path, st.st_mtime_ns, st.st_size))
            except OSError:
                sig.append((cur, -1, -1))
    sig.sort()
    return (tuple((str(d[0]), d[1], tuple(d[2]) if len(d) > 2 else ()) for d in dirs), tuple(sig))


def _cached_registry(dirs: list[tuple]):
    """Registro de skills de `dirs`, reutilizado mientras no cambie ningún fichero (mtime/tamaño). Mismo resultado que `_registry`."""
    key = _signature(dirs)
    with _reg_lock:
        hit = _reg_cache.get(key)
    if hit is not None:
        return hit
    with tempfile.TemporaryDirectory() as empty:
        reg = _registry(dirs, Path(empty))
    with _reg_lock:
        while len(_reg_cache) >= _CACHE_MAX:
            _reg_cache.pop(next(iter(_reg_cache)))
        _reg_cache[key] = reg
    return reg


def _all_dirs(plugins_dir: Path, data_dir: Path) -> tuple[list[dict], list[tuple], dict]:
    cat = pl.catalog(plugins_dir, pl.user_plugins_dir(data_dir))
    st = pl.load_state(data_dir)
    dirs: list[tuple] = []
    for p in cat:
        modos = tuple(p["modes"])
        for sub in ("skills", "commands"):
            if (Path(p["dir"]) / sub).exists():
                dirs.append((Path(p["dir"]) / sub, p["id"], modos))
    return cat, dirs, st


def _lines(reg, plugin: str | None = None) -> list[tuple[str, str]]:
    """(id, línea del índice) de las skills que el modelo puede lanzar (las del índice del prompt)."""
    from app.skills.curation import in_index, index_line
    return [(i, index_line(s)) for i, s in sorted(reg.skills.items()) if in_index(s) and (plugin is None or s.plugin == plugin)]


def _mcp_tokens(connectors: list[str], mcp_tools: list[dict] | None) -> int | None:
    if mcp_tools is None:
        return None
    from app.harness import instruction_audit as ia
    por = {m["server"]: m["tokens"] for m in ia.extension_costs([], mcp_tools)["mcp"]}
    return sum(por.get(c, 0) for c in connectors)


def measure(plugins_dir: Path, data_dir: Path, *, usage: dict | None = None, mcp_tools: list[dict] | None = None,
            now: float | None = None, install_ids: dict | None = None, tx_available: bool | None = None) -> dict:
    """`usage`: {skill_id: {activations,last_used,first_seen}} o None. `install_ids`: {plugin_id: install_id} (de install_tx, si existe)."""
    from app.skills import spec
    now = now if now is not None else time.time()
    plugins_dir, data_dir = Path(plugins_dir), Path(data_dir)
    cat, dirs, st = _all_dirs(plugins_dir, data_dir)
    reg = _cached_registry(dirs)
    rows = []
    total_active = 0
    by_plugin: dict[str, list] = {}                       # una sola pasada (antes: 98 plugins × 350 skills × in_index)
    for i, sk in reg.skills.items():
        by_plugin.setdefault(sk.plugin, []).append((i, sk))
    lines_all = dict(_lines(reg))
    for p in cat:
        enabled = pl.is_enabled(p, st)
        mine = by_plugin.get(p["id"], [])
        idx = {i: lines_all[i] for i, _ in mine if i in lines_all}
        if_enabled = sum(_est(v) for v in idx.values())
        on_demand = sum(spec.est_tokens(s.body or "") for _, s in mine)
        comps = sorted(({"id": i, "tokens_always": _est(idx[i]) if i in idx else 0, "tokens_on_demand": spec.est_tokens(s.body or ""),
                         "in_prompt_index": i in idx} for i, s in mine), key=lambda c: -c["tokens_always"])
        used = [float(usage[i]["last_used"]) for i, _ in mine if usage and (usage.get(i) or {}).get("last_used")]
        acts = sum(int((usage.get(i) or {}).get("activations") or 0) for i, _ in mine) if usage is not None else None
        last = max(used) if used else None
        days = round((now - last) / 86400, 1) if last else None
        unused = None if usage is None else (not used and acts == 0) or (days is not None and days >= UNUSED_DAYS)
        mcp_t = _mcp_tokens(list(p.get("connectors") or []), mcp_tools)
        always = if_enabled if enabled else 0
        total_active += always + (mcp_t or 0 if enabled else 0)
        removable = (pl.user_plugins_dir(data_dir) / p["id"]).is_dir()
        rows.append({
            "id": p["id"], "name": p["name"], "version": p.get("version") or "", "origin": p.get("origin") or "", "enabled": enabled,
            "tokens_always": always, "tokens_if_enabled": if_enabled, "tokens_on_demand": on_demand, "tokens_mcp": mcp_t,
            "heaviest": comps[0]["id"] if comps and comps[0]["tokens_always"] else None, "components": comps[:20],
            "last_used": last, "days_since_use": days, "activations": acts, "usage_known": usage is not None, "unused": unused,
            "install_id": (install_ids or {}).get(p["id"]), "removable": removable,
            "actions": {"disable": {"method": "POST", "path": f"/api/plugins/{p['id']}", "body": {"enabled": False}} if enabled else None,
                        "enable": {"method": "POST", "path": f"/api/plugins/{p['id']}", "body": {"enabled": True}} if not enabled else None,
                        "uninstall_plan": {"method": "GET", "path": f"/api/installed/{p['id']}/uninstall-plan"} if removable else None}})
    rows.sort(key=lambda r: (-r["tokens_always"], r["id"]))
    return {"basis": BASIS, "usage_known": usage is not None, "mcp_known": mcp_tools is not None, "unused_days": UNUSED_DAYS,
            "total_always_tokens": total_active, "plugins": rows, "plan_available": bool(tx_available),
            "note": "Los tokens «siempre activos» son el coste por petición del índice de skills; el uso de herramientas MCP no se registra."}


REAL_MAX_SKILLS = 8                                  # lo que pasa routes/agent.py a metadata_block (capa ⑤)


def prompt_index_tokens(plugins_dir: Path, data_dir: Path, *, exclude: str | None = None, max_skills: int = 10 ** 6,
                        max_tokens: int | None = None) -> int:
    """Tokens del índice de skills del prompt inicial con los plugins ACTIVOS (menos `exclude`), medidos con `metadata_block` real.
    Por defecto SIN topes (coste de lo instalado); con `max_skills`/`max_tokens` reproduce los topes reales del prompt del agente."""
    dirs = [d for d in pl.enabled_skill_dirs(Path(plugins_dir), Path(data_dir)) if d[1] != exclude]
    reg = _cached_registry(dirs)
    texto, _ = reg.metadata_block("", max_skills=max_skills, tokens_per_skill=100, max_tokens=max_tokens)
    lineas = [x for x in texto.splitlines()[1:] if x.startswith("- ")]
    return sum(_est(x) for x in lineas)


def verify_reduction(plugins_dir: Path, data_dir: Path, plugin_id: str) -> dict:
    """Mide el prompt inicial real con y sin el plugin y lo compara con lo que la pantalla muestra (`tokens_always`)."""
    con = prompt_index_tokens(plugins_dir, data_dir)
    sin = prompt_index_tokens(plugins_dir, data_dir, exclude=plugin_id)
    row = next((r for r in measure(plugins_dir, data_dir)["plugins"] if r["id"] == plugin_id), None)
    shown = row["tokens_always"] if row else None
    from app.skills.curation import DEFAULTS
    tope = DEFAULTS["index_tokens"]
    rc = prompt_index_tokens(plugins_dir, data_dir, max_skills=REAL_MAX_SKILLS, max_tokens=tope)
    rs = prompt_index_tokens(plugins_dir, data_dir, exclude=plugin_id, max_skills=REAL_MAX_SKILLS, max_tokens=tope)
    return {"plugin": plugin_id, "prompt_with": con, "prompt_without": sin, "reduction": con - sin, "shown": shown,
            "matches": shown is not None and (con - sin) == shown, "enabled": bool(row and row["enabled"]),
            "real_prompt": {"max_skills": REAL_MAX_SKILLS, "max_tokens": tope, "with": rc, "without": rs, "reduction": rc - rs,
                            "note": "con los topes reales del prompt (8 skills, presupuesto del índice) otras skills pueden ocupar el hueco"}}


def uninstall_plan(install_id: str, project: str | None = None, keep_data: bool = False, tx: Any = None) -> dict:
    """Plan de desinstalación de N1 (`install_tx.uninstall(..., dry_run=True)`). Sin ese módulo no se inventa un plan."""
    if tx is None:
        try:
            from app.installation import transactions as tx                     # type: ignore[no-redef]
        except ImportError:
            return {"available": False, "reason": "install_tx no está disponible"}
    if not hasattr(tx, "uninstall"):
        return {"available": False, "reason": "install_tx todavía no ofrece uninstall"}
    try:
        return {"available": True, "plan": tx.uninstall(install_id, dry_run=True, keep_data=keep_data, project=project)}
    except Exception as exc:                                       # noqa: BLE001 — InstallError de N1: id desconocido, etc.
        return {"available": False, "reason": str(exc)[:200]}
