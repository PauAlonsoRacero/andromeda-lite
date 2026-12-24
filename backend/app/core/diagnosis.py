"""core/diagnosis.py — diagnóstico local y perfil de recursos (P75).

Reutiliza lo que ya existe (HardwareDetector, inference_tuning, sandbox.detect, secrets_store, settings) sin un gestor
paralelo. Cada dato lleva su `clase`: observado (medido ahora) | estimado (derivado de una tabla o un valor declarado)
| desconocido (no se pudo medir). Las estimaciones NUNCA se presentan como benchmarks: `profile()` separa harness,
modelo y KV y SOLO devuelve tiempos medidos de verdad (si no hubo medición, «desconocido»).
NO instala, NO descarga modelos, NO cambia servicios, NO repara: las reparaciones son `acciones` propuestas, cada una
con `requiere_autorizacion=True`, para que el usuario las ejecute por el pipeline normal.
`export()` sanitiza (rutas personales, secretos) antes de escribir.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path


def _c(valor, clase: str, fuente: str, nota: str = "") -> dict:
    return {"valor": valor, "clase": clase, "fuente": fuente, **({"nota": nota} if nota else {})}


DESC = _c(None, "desconocido", "sin medición")


def hardware(hw=None) -> dict:
    """`hw` = HardwareInfo ya detectado (app.state.hardware). Datos incompletos → desconocido, no un número por defecto."""
    if hw is None:
        return {k: DESC for k in ("os", "cpu", "ram_total_gb", "ram_available_gb", "vram_gb", "acceleration")}
    g = lambda k: getattr(hw, k, None)  # noqa: E731
    out = {"os": _c(g("os"), "observado", "platform") if g("os") else DESC,
           "cpu": _c(g("cpu_model"), "observado", "detector") if g("cpu_model") else DESC,
           "ram_total_gb": _c(g("ram_total_gb"), "observado", "psutil") if g("ram_total_gb") else DESC,
           "ram_available_gb": _c(g("ram_available_gb"), "observado", "psutil") if g("ram_available_gb") is not None else DESC,
           "acceleration": _c(g("acceleration"), "observado", "detector") if g("acceleration") else DESC}
    v = g("total_vram_gb")
    if os.environ.get("ANDROMEDA_HOST_VRAM_GB"):
        out["vram_gb"] = _c(v, "estimado", "ANDROMEDA_HOST_VRAM_GB", "declarada por entorno, no medida")
    elif g("acceleration") == "metal":
        out["vram_gb"] = _c(v, "estimado", "memoria unificada", "fracción de la RAM, no una medición de GPU")
    elif v:
        out["vram_gb"] = _c(v, "observado", "detector")
    else:
        out["vram_gb"] = DESC
    return out


def disk(path: str | Path) -> dict:
    try:
        u = shutil.disk_usage(path)
        libre = round(u.free / 1e9, 1)
        return {"free_gb": _c(libre, "observado", "disk_usage"), "saturado": libre < 1.0}
    except OSError as exc:
        return {"free_gb": _c(None, "desconocido", f"disk_usage: {exc.strerror or 'error'}"), "saturado": None}


def permissions(data_dir: str | Path) -> dict:
    d = Path(data_dir)
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / ".perm-probe"
        probe.write_text("x", encoding="utf-8")
        probe.unlink()
        return {"data_dir_writable": _c(True, "observado", "escritura de prueba")}
    except OSError as exc:
        return {"data_dir_writable": _c(False, "observado", f"{type(exc).__name__}")}


def models(tags: dict | None, wanted: list[str]) -> dict:
    """`tags` = respuesta de /api/tags (None si Ollama no responde)."""
    if tags is None:
        return {"provider": _c("caído", "observado", "/api/tags sin respuesta"), "missing": _c(None, "desconocido", "proveedor caído")}
    nombres = {m.get("name", "").split(":")[0] for m in tags.get("models", [])} | {m.get("name", "") for m in tags.get("models", [])}
    faltan = [w for w in wanted if w not in nombres and w.split(":")[0] not in nombres]
    return {"provider": _c("ok", "observado", "/api/tags"), "missing": _c(faltan, "observado", "/api/tags")}


def requested_vs_effective(requested: dict, effective: dict) -> list[dict]:
    """Diferencias entre lo pedido en configuración y lo que de verdad se aplica (sandbox, num_ctx, red…)."""
    out = []
    for k in sorted(set(requested) | set(effective)):
        r, e = requested.get(k, "desconocido"), effective.get(k, "desconocido")
        if r != e:
            out.append({"ajuste": k, "solicitado": r, "efectivo": e})
    return out


def profile(timings: dict | None) -> dict:
    """{fase: ms medidos} → harness / modelo / kv separados. Sin medición = desconocido, nunca estimado."""
    t = timings or {}
    def pick(*ks):
        v = [t[k] for k in ks if isinstance(t.get(k), (int, float))]
        return _c(round(sum(v), 1), "observado", "+".join(k for k in ks if k in t)) if v else DESC
    return {"harness_ms": pick("prompt_build_ms", "context_ms", "tools_ms"),
            "model_ms": pick("prompt_eval_ms", "eval_ms"),
            "kv_ms": pick("load_ms"),
            "fases": {k: _c(v, "observado", "medido") for k, v in t.items() if isinstance(v, (int, float))}}


def actions(report: dict) -> list[dict]:
    """Reparaciones PROPUESTAS; ninguna se ejecuta aquí."""
    acts = []
    m = report.get("models", {})
    if m.get("provider", {}).get("valor") == "caído":
        acts.append({"id": "arrancar-ollama", "texto": "Arrancar Ollama (no lo hace el diagnóstico)", "requiere_autorizacion": True})
    for mod in (m.get("missing", {}).get("valor") or []):
        acts.append({"id": f"descargar-{mod}", "texto": f"Descargar el modelo {mod} con `ollama pull`", "requiere_autorizacion": True})
    if report.get("disk", {}).get("saturado"):
        acts.append({"id": "liberar-disco", "texto": "Liberar espacio (menos de 1 GB libre)", "requiere_autorizacion": True})
    if report.get("permissions", {}).get("data_dir_writable", {}).get("valor") is False:
        acts.append({"id": "permisos-datos", "texto": "Revisar permisos de la carpeta de datos", "requiere_autorizacion": True})
    for d in report.get("diffs", []):
        acts.append({"id": f"ajuste-{d['ajuste']}", "texto": f"«{d['ajuste']}» pedido {d['solicitado']!r} pero efectivo {d['efectivo']!r}",
                     "requiere_autorizacion": True})
    return acts


def run(*, hw=None, data_dir: str | Path, tags: dict | None, wanted: list[str], requested: dict | None = None,
        effective: dict | None = None, timings: dict | None = None, sandbox_kind: str | None = None,
        transport: str | None = None) -> dict:
    rep = {"ts": time.time(), "hardware": hardware(hw), "disk": disk(data_dir), "permissions": permissions(data_dir),
           "models": models(tags, wanted), "isolation": _c(sandbox_kind, "observado", "sandbox.detect") if sandbox_kind else DESC,
           "transport": _c(transport, "observado", "runtime") if transport else DESC,
           "diffs": requested_vs_effective(requested or {}, effective or {}), "profile": profile(timings)}
    rep["actions"] = actions(rep)
    rep["nota"] = "Las entradas «estimado» NO son benchmarks; «desconocido» no se rellena. El diagnóstico no cambia nada."
    return rep


def export(rep: dict, path: str | Path) -> Path:
    from app.core.runs.events import redact
    from app.security.log_redaction import sanitize
    txt = sanitize(json.dumps(redact(rep), ensure_ascii=False, indent=1))
    p = Path(path)
    p.write_text(txt, encoding="utf-8")
    return p
