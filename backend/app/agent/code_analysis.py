"""agent/code_analysis.py — NEW-51: análisis de datos expresado como un pequeño programa, visible y reproducible.

Reutiliza el ejecutor aislado de P46 (`agent/codemode.run`): proceso hijo `python -I` dentro del sandbox del SO sin red cuando existe,
entorno mínimo, 30 s, 256 MB, cwd en un temporal propio y un audit hook que deniega sockets, subprocesos y abrir archivos fuera del
temporal. Aquí se añade lo que faltaba para un análisis:
  · entradas autorizadas: el script SOLO ve copias de los archivos que se le dan (`inputs/<nombre>`), con tope de tamaño;
  · artefacto reproducible: `<datos>/analyses/<id>/` con `script.py`, copias de las entradas, y `manifest.json` (huellas sha256 de
    script, entradas y salida, límites, resultado). `reproduce(id)` lo vuelve a ejecutar y compara la salida;
  · comprobación independiente (opcional): el backend calcula por su cuenta, sin el script, una cifra sencilla de una entrada CSV
    (suma, media, mínimo, máximo o número de filas de una columna) y la compara con el campo que el script imprimió como JSON;
  · permisos: la herramienta `run_analysis` solo existe cuando el usuario activa la ejecución de comandos y SIEMPRE pregunta
    mostrando el script (como `run_command`). No expone herramientas al script: solo calcula sobre sus entradas.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import time
import uuid
from pathlib import Path

from app.platform_support import paths as _paths

MAX_INPUTS = 10
MAX_INPUT_BYTES = 5 * 1024 * 1024
MAX_SCRIPT = 20_000
CHECK_KINDS = ("sum", "mean", "min", "max", "count")
_NAME = re.compile(r"[\w.-]{1,80}")


class AnalysisError(Exception):
    def __init__(self, key: str, msg: str = ""):
        self.key = key
        super().__init__(msg or key)


def store_dir() -> Path:
    return _paths.data_dir() / "analyses"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _validate(script: str, inputs: dict[str, bytes]) -> None:
    if not isinstance(script, str) or not script.strip():
        raise AnalysisError("analysis_script_required")
    if len(script) > MAX_SCRIPT:
        raise AnalysisError("analysis_script_too_long")
    if len(inputs) > MAX_INPUTS or sum(len(v) for v in inputs.values()) > MAX_INPUT_BYTES:
        raise AnalysisError("analysis_inputs_too_big")
    for n in inputs:
        if not _NAME.fullmatch(n) or n.startswith("."):
            raise AnalysisError("analysis_bad_input_name")


def _last_json(output: str):
    for line in reversed([x for x in (output or "").splitlines() if x.strip()]):
        try:
            return json.loads(line)
        except ValueError:
            return None
    return None


def independent_check(check: dict | None, inputs: dict[str, bytes], output: str) -> dict:
    """Recalcula aparte (sin ejecutar el script) una cifra de un CSV y la compara con lo que imprimió el script."""
    if not check:
        return {"status": "not_requested"}
    kind, src, col, field = check.get("kind"), check.get("input"), check.get("column"), check.get("field")
    if kind not in CHECK_KINDS or src not in inputs or not field or (kind != "count" and not col):
        return {"status": "invalid", "detail": "check: kind/input/column/field"}
    try:
        rows = list(csv.DictReader(io.StringIO(inputs[src].decode("utf-8-sig"))))
        if kind == "count":
            expected = float(len(rows))
        else:
            vals = [float(r[col]) for r in rows if str(r.get(col, "")).strip() != ""]
            if not vals:
                return {"status": "invalid", "detail": "columna vacía"}
            expected = {"sum": sum(vals), "mean": sum(vals) / len(vals), "min": min(vals), "max": max(vals)}[kind]
    except (KeyError, ValueError, UnicodeDecodeError) as exc:
        return {"status": "invalid", "detail": type(exc).__name__}
    res = _last_json(output)
    got = res.get(field) if isinstance(res, dict) else None
    if not isinstance(got, (int, float)) or isinstance(got, bool):
        return {"status": "no_result", "expected": expected, "detail": f"el script no imprimió {{\"{field}\": número}} en la última línea"}
    ok = abs(float(got) - expected) <= 1e-6 * max(1.0, abs(expected))
    return {"status": "match" if ok else "mismatch", "expected": expected, "got": got, "kind": kind, "column": col}


async def _execute(script: str, inputs: dict[str, bytes], *, use_os_sandbox: bool, max_seconds: float):
    from app.agent import codemode
    async def _sin_herramientas(nombre, args):
        raise RuntimeError("el análisis no tiene herramientas")
    t0 = time.monotonic()
    r = await codemode.run(script, [], _sin_herramientas, use_os_sandbox=use_os_sandbox, files=inputs, max_seconds=max_seconds)
    return r, int((time.monotonic() - t0) * 1000)


async def run_analysis(script: str, inputs: dict[str, bytes], *, check: dict | None = None, origin: dict | None = None,
                       use_os_sandbox: bool = True, max_seconds: float | None = None) -> dict:
    """Ejecuta y guarda el artefacto (también si falla: el fallo es parte de lo reproducible)."""
    from app.agent import codemode
    from app.platform_support.fsutil import atomic_write_bytes, atomic_write_text
    _validate(script, inputs)
    secs = float(max_seconds or codemode.MAX_SECONDS)
    res, ms = await _execute(script, inputs, use_os_sandbox=use_os_sandbox, max_seconds=secs)
    aid = "an-" + uuid.uuid4().hex[:12]
    d = store_dir() / aid
    (d / "inputs").mkdir(parents=True, exist_ok=True)
    atomic_write_text(d / "script.py", script)
    for n, b in inputs.items():
        atomic_write_bytes(d / "inputs" / n, b)
    manifest = {
        "id": aid, "format": "andromeda-analysis/1", "created_at": time.time(),
        "script": {"file": "script.py", "sha256": _sha(script.encode("utf-8"))},
        "inputs": [{"name": n, "file": f"inputs/{n}", "bytes": len(b), "sha256": _sha(b), "origin": (origin or {}).get(n)}
                   for n, b in sorted(inputs.items())],
        "run": {"ok": res.ok, "error": res.error, "ms": ms, "output": res.output, "output_sha256": _sha(res.output.encode("utf-8"))},
        "limits": {"seconds": secs, "memory_bytes": codemode.MAX_MEMORY, "network": False, "files": "solo inputs/ y el temporal",
                   "os_sandbox": bool(use_os_sandbox)},
        "check": check or None,
        "verification": independent_check(check, inputs, res.output) if res.ok else {"status": "not_run"},
        "reproduce": "cd <carpeta del artefacto> && python3 -I script.py  (lee inputs/<nombre>)",
    }
    atomic_write_text(d / "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
    return manifest


def load(aid: str) -> dict | None:
    if not re.fullmatch(r"an-[0-9a-f]{12}", aid or ""):
        return None
    try:
        m = json.loads((store_dir() / aid / "manifest.json").read_text(encoding="utf-8"))
        m["script_text"] = (store_dir() / aid / "script.py").read_text(encoding="utf-8")
        return m
    except (OSError, ValueError):
        return None


def list_all(limit: int = 50) -> list[dict]:
    out = []
    for p in sorted(store_dir().glob("an-*/manifest.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:limit]:
        try:
            m = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append({"id": m["id"], "created_at": m.get("created_at"), "ok": m["run"]["ok"],
                    "verification": (m.get("verification") or {}).get("status"), "inputs": [i["name"] for i in m.get("inputs", [])]})
    return out


async def reproduce(aid: str, *, use_os_sandbox: bool = True) -> dict:
    """Vuelve a ejecutar el script guardado con las entradas guardadas (comprobando sus huellas) y compara la salida."""
    m = load(aid)
    if m is None:
        raise AnalysisError("analysis_not_found")
    d = store_dir() / aid
    script = (d / "script.py").read_text(encoding="utf-8")
    if _sha(script.encode("utf-8")) != m["script"]["sha256"]:
        raise AnalysisError("analysis_tampered")
    inputs = {}
    for i in m["inputs"]:
        b = (d / i["file"]).read_bytes()
        if _sha(b) != i["sha256"]:
            raise AnalysisError("analysis_tampered")
        inputs[i["name"]] = b
    res, ms = await _execute(script, inputs, use_os_sandbox=use_os_sandbox, max_seconds=float(m["limits"]["seconds"]))
    same = _sha(res.output.encode("utf-8")) == m["run"]["output_sha256"] and res.ok == m["run"]["ok"]
    return {"id": aid, "reproduced": same, "ok": res.ok, "error": res.error, "ms": ms, "output": res.output,
            "verification": independent_check(m.get("check"), inputs, res.output) if res.ok else {"status": "not_run"}}


# ── herramienta del agente ────────────────────────────────────────────────────────────────────────────────────────────────
def _handler(ctx, args: dict) -> str:
    import asyncio

    from app.execution.tools import ToolError
    from app.core.workspace import WorkspaceError, _resolve_inside
    root = ctx.workspace.root
    inputs, origin = {}, {}
    paths = args.get("inputs") or []
    if not isinstance(paths, list):
        raise ToolError("inputs debe ser una lista de rutas del proyecto")
    for rel in paths[:MAX_INPUTS + 1]:
        try:
            p = _resolve_inside(root, str(rel))                # traversal, absolutas, enlaces que salen, rutas sensibles
        except WorkspaceError as exc:
            raise ToolError(str(exc)) from exc
        if not p.is_file():
            raise ToolError(f"no existe: {rel}")
        name = p.name
        if name in inputs:
            raise ToolError(f"dos entradas con el mismo nombre: {name}")
        if p.stat().st_size > MAX_INPUT_BYTES:
            raise ToolError("entrada demasiado grande")
        inputs[name], origin[name] = p.read_bytes(), str(rel)
    try:
        m = asyncio.run(run_analysis(str(args.get("script") or ""), inputs, check=args.get("check") or None, origin=origin))
    except AnalysisError as exc:
        raise ToolError(exc.key) from exc
    ver = m["verification"]
    return (f"Análisis {m['id']} ({'ok' if m['run']['ok'] else 'error: ' + m['run']['error']}) · entradas: "
            + ", ".join(f"{i['name']} ({i['bytes']} B)" for i in m["inputs"])
            + f" · comprobación independiente: {ver.get('status')}"
            + (f" (esperado {ver.get('expected')}, obtenido {ver.get('got')})" if ver.get("status") in ("match", "mismatch") else "")
            + f"\nSalida:\n{m['run']['output'][:3000]}\nArtefacto reproducible: analyses/{m['id']}")


def register_analysis_tool(reg) -> None:
    from app.execution.tools import Tool
    reg.register(Tool("run_analysis",
                      "Ejecuta un script Python de análisis SIN red, con 30 s y 256 MB, que solo puede leer las entradas dadas en "
                      "inputs/<nombre>. Imprime el resultado; si quieres comprobación independiente, imprime en la última línea un JSON "
                      "con el campo indicado en `check` ({kind: sum|mean|min|max|count, input, column, field}). Guarda un artefacto "
                      "reproducible.",
                      {"type": "object", "properties": {
                          "script": {"type": "string", "description": "Código Python"},
                          "inputs": {"type": "array", "items": {"type": "string"}, "description": "Rutas del proyecto a analizar"},
                          "check": {"type": "object", "description": "Comprobación independiente opcional"}},
                       "required": ["script"]}, _handler, category="exec", danger="execute"))
