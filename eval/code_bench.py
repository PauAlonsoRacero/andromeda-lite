#!/usr/bin/env python3
"""HAR-A11 — banco de tareas de Andromeda Code (crear página, corregir fallo, refactor).

Ejecuta cada tarea de `eval/code_bench_tasks.json` con el MISMO bucle de producción (`AgentLoop` + `build_registry`, con
`apply_patch`) sobre un espacio de trabajo temporal, y mide por tarea: rondas (pasos), llamadas a herramientas, errores de
herramienta, tiempo, tokens (si el proveedor los da), motivo de parada y éxito. El éxito es el ESTADO FINAL de los archivos
(`checks`), nunca lo que diga el agente.

  python -m eval.code_bench                          # proveedor simulado (oráculo determinista; no mide ningún modelo)
  python -m eval.code_bench --ci                     # igual, y sale con 1 si alguna tarea falla (puerta de CI)
  python -m eval.code_bench --ollama --model qwen3:8b [--reps 3] [--tool-mode native|structured|text]

Con --ollama escribe `eval/results/code-bench-<modelo>-<sha>-<fecha>.json` (+ .md). `sha` es el commit del repo (o «sin-git»)
y `tareas_sha` identifica la versión del banco: dos resultados solo son comparables si coinciden. Ese directorio sigue
ignorado por git: los resultados son locales salvo que se versionen a propósito.
Códigos de salida: 0 bien · 1 alguna tarea falló (solo con --ci) · 3 no hay Ollama.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ / "backend") not in sys.path:
    sys.path.insert(0, str(RAIZ / "backend"))

TAREAS = RAIZ / "eval" / "code_bench_tasks.json"
RESULTS = RAIZ / "eval" / "results"
MAX_ROUNDS = 12


def cargar_tareas(path: Path = TAREAS) -> tuple[list[dict], str]:
    raw = path.read_bytes()
    return json.loads(raw)["tareas"], hashlib.sha256(raw).hexdigest()[:12]


def repo_sha() -> str:
    try:
        r = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=RAIZ, capture_output=True, text=True,  # nosec B603 B607
                           timeout=5)
        return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else "sin-git"
    except (OSError, subprocess.SubprocessError):
        return "sin-git"


# ── comprobación del estado final ───────────────────────────────────────────────────────────────────────────────────────
def comprobar(root: Path, checks: list[dict]) -> list[str]:
    """Devuelve la lista de checks que fallan (vacía = éxito)."""
    fallos = []
    for c in checks:
        t = c["tipo"]
        p = root / c.get("ruta", "")
        txt = p.read_text(encoding="utf-8", errors="replace") if c.get("ruta") and p.is_file() else None
        if t == "existe":
            ok = p.is_file()
        elif t == "contiene":
            ok = txt is not None and c["texto"] in txt
        elif t == "no_contiene":
            ok = txt is not None and c["texto"] not in txt
        elif t == "cuenta":
            ok = txt is not None and txt.count(c["texto"]) == c["veces"]
        elif t == "python":
            env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "LANG") if k in os.environ}
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            try:
                r = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, '.')\n" + c["codigo"]],  # nosec B603
                                   cwd=root, env=env, capture_output=True, text=True, timeout=20)
                ok = r.returncode == 0
            except subprocess.TimeoutExpired:
                ok = False
        else:
            raise ValueError(f"check desconocido: {t}")
        if not ok:
            fallos.append(f"{t}:{c.get('ruta') or c.get('codigo', '')[:40]}")
    return fallos


# ── proveedores ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def proveedor_oraculo(tarea: dict):
    """Proveedor simulado: reproduce el guion `oraculo` ronda a ronda y termina con un mensaje. Determinista."""
    from app.agent.loop import ModelReply
    rondas = list(tarea.get("oraculo") or [])

    async def chat(messages, opts):
        if rondas:
            return ModelReply(content="", tool_calls=[dict(c) for c in rondas.pop(0)])
        return ModelReply(content="Hecho.")
    return chat


def proveedor_ollama(base_url: str, model: str):
    from app.inference.backend import OllamaBackend
    b = OllamaBackend(base_url, model, timeout=600)
    return lambda tarea: b.chat


# ── ejecución ───────────────────────────────────────────────────────────────────────────────────────────────────────────
SYSTEM = ("Eres Andromeda Code, un agente de programación local. Trabajas dentro de la carpeta del proyecto con las "
          "herramientas disponibles. Haz los cambios pedidos en los archivos y termina con un resumen breve.")


async def ejecutar_tarea(tarea: dict, chat, *, tool_mode: str = "native", max_rounds: int = MAX_ROUNDS, detalle: bool = False) -> dict:
    """Una tarea en un espacio temporal. Con `detalle=True` (P6b, banco multimodelo) la fila lleva además `eventos` (herramientas,
    avisos y paradas, recortados) y `texto` (respuesta final) para clasificar los errores; por defecto la fila es la de siempre."""
    from app.agent.loop import AgentLoop
    from app.agent.registry import build_registry
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace
    with tempfile.TemporaryDirectory(prefix="code-bench-") as d:
        root = Path(d) / "ws"
        root.mkdir()
        for rel, contenido in (tarea.get("archivos") or {}).items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(contenido, encoding="utf-8")
        from app.core.version_store import VersionStore
        ws = Workspace(root=root.resolve(), versions=VersionStore(root.resolve(), Path(d) / "versions"))   # en la temporal: ni toca los datos del usuario ni deja la conexión abierta
        ws.checkpoint = ws.versions.begin("bench", tarea["id"], "agente")
        reg = build_registry(run_command=False, web=False, documents=False, memory=False, cli=False, patch=True)
        loop = AgentLoop(reg, chat, ToolContext(ws), tool_mode=tool_mode, mode="act", max_rounds=max_rounds,
                         claims_check=False)
        t0 = time.perf_counter()
        error = None
        try:
            from app.code.project_map import system_layer as _mapa    # HARNESS-EVIDENCIA: igual que en producción (Code)
            _m = _mapa(root.resolve())
            r = await loop.run([{"role": "system", "content": SYSTEM}, *([{"role": "system", "content": _m}] if _m else []),
                                {"role": "user", "content": tarea["prompt"]}])
            rondas, parada, eventos = r.rounds, r.stop_reason, r.events
        except Exception as exc:                          # noqa: BLE001 — una tarea rota se anota, no tumba el banco
            rondas, parada, eventos, error = 0, "error", list(getattr(loop, "events", []) or []), f"{type(exc).__name__}: {exc}"[:200]
        segundos = time.perf_counter() - t0
        herramientas = [e for e in eventos if e.get("type") == "tool"]
        uso = [e for e in eventos if e.get("type") == "usage"]
        try:
            fallos = comprobar(root, tarea["checks"])
        finally:                                          # también si comprobar falla: si no, 3 descriptores por tarea
            ws.versions.close()
    extra = {}
    if detalle:
        extra = {"texto": (getattr(r, "text", "") if error is None else "")[:2000],
                 "eventos": [{k: (str(v)[:300] if k == "result" else v) for k, v in e.items() if k in ("type", "name", "ok", "result", "text", "reason", "ms", "cached")}
                             for e in eventos if e.get("type") in ("tool", "warning", "stopped", "loop_warning")]}
    return {**extra,
        "id": tarea["id"], "familia": tarea["familia"], "exito": not fallos and error is None, "fallos": fallos,
        "rondas": rondas, "llamadas": len(herramientas), "errores_herramienta": sum(1 for e in herramientas if not e.get("ok")),
        "herramientas": sorted({str(e.get("name")) for e in herramientas}), "segundos": round(segundos, 3),
        "tokens_entrada": sum(int(e.get("prompt_eval_count") or 0) for e in uso) or None,
        "tokens_salida": sum(int(e.get("eval_count") or 0) for e in uso) or None,
        "parada": parada, "error": error,
    }


def resumir(filas: list[dict]) -> dict:
    def bloque(fs: list[dict]) -> dict:
        n = len(fs)
        return {"n": n, "exito": round(sum(f["exito"] for f in fs) / n, 3) if n else None,
                "rondas_mediana": statistics.median(f["rondas"] for f in fs) if n else None,
                "errores_herramienta": sum(f["errores_herramienta"] for f in fs),
                "llamadas": sum(f["llamadas"] for f in fs),
                "tasa_error_herramienta": round(sum(f["errores_herramienta"] for f in fs) / max(1, sum(f["llamadas"] for f in fs)), 3),
                "segundos_mediana": round(statistics.median(f["segundos"] for f in fs), 3) if n else None}
    fams = sorted({f["familia"] for f in filas})
    return {"global": bloque(filas), "por_familia": {k: bloque([f for f in filas if f["familia"] == k]) for k in fams}}


async def correr(tareas: list[dict], fabrica, *, reps: int = 1, tool_mode: str = "native") -> list[dict]:
    filas = []
    for t in tareas:
        for rep in range(reps):
            fila = await ejecutar_tarea(t, fabrica(t), tool_mode=tool_mode)
            fila["rep"] = rep + 1
            filas.append(fila)
    return filas


def informe_md(res: dict) -> str:
    g = res["resumen"]["global"]
    out = [f"# Banco de Code (HAR-A11) — {res['proveedor']} {res.get('modelo') or ''}".rstrip(), "",
           f"- Commit: `{res['sha']}` · banco `{res['tareas_sha']}` · modo `{res['tool_mode']}` · {res['fecha']}",
           f"- Éxito global: {g['exito']} (n={g['n']}) · errores de herramienta: {g['errores_herramienta']}/{g['llamadas']}", "",
           "| Tarea | Rep | Éxito | Rondas | Llamadas | Errores | s | Parada |", "|---|---|---|---|---|---|---|---|"]
    for f in res["tareas"]:
        out.append(f"| {f['id']} | {f['rep']} | {'sí' if f['exito'] else 'no'} | {f['rondas']} | {f['llamadas']} | "
                   f"{f['errores_herramienta']} | {f['segundos']} | {f['parada'] or '—'} |")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--ollama", action="store_true", help="usar Ollama real (OLLAMA_HOST o 127.0.0.1:11434)")
    ap.add_argument("--model", default="")
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--tool-mode", default="native", choices=("native", "structured", "text"))
    ap.add_argument("--solo", default="", help="ids de tarea separados por comas")
    ap.add_argument("--ci", action="store_true", help="sale con 1 si alguna tarea falla")
    ap.add_argument("--salida", default="", help="ruta del JSON (por defecto, eval/results/ solo con --ollama)")
    a = ap.parse_args(argv)
    os.environ.setdefault("ANDROMEDA_ENVIRONMENT", "test" if not a.ollama else os.environ.get("ANDROMEDA_ENVIRONMENT", ""))
    tareas, tsha = cargar_tareas()
    if a.solo:
        ids = set(a.solo.split(","))
        tareas = [t for t in tareas if t["id"] in ids]
    if a.ollama:
        if not a.model:
            ap.error("--ollama necesita --model")
        base = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
        base = base if "://" in base else f"http://{base}"
        try:
            import httpx
            httpx.get(f"{base}/api/tags", timeout=3).raise_for_status()
        except Exception as exc:                          # noqa: BLE001
            print(f"No responde Ollama en {base}: {exc}")
            return 3
        fabrica, proveedor = proveedor_ollama(base, a.model), "ollama"
    else:
        fabrica, proveedor = proveedor_oraculo, "simulado"
    filas = asyncio.run(correr(tareas, fabrica, reps=a.reps, tool_mode=a.tool_mode))
    res = {"proveedor": proveedor, "modelo": a.model or None, "sha": repo_sha(), "tareas_sha": tsha, "tool_mode": a.tool_mode,
           "fecha": time.strftime("%Y-%m-%dT%H:%M:%S"), "plataforma": f"{platform.system()} {platform.machine()}",
           "python": platform.python_version(), "reps": a.reps, "resumen": resumir(filas), "tareas": filas}
    destino = Path(a.salida) if a.salida else None
    if destino is None and a.ollama:
        RESULTS.mkdir(parents=True, exist_ok=True)
        modelo = a.model.replace(":", "_").replace("/", "_")
        destino = RESULTS / f"code-bench-{modelo}-{res['sha']}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    if destino:
        destino.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        destino.with_suffix(".md").write_text(informe_md(res), encoding="utf-8")
        print(f"Escrito {destino}")
    print(informe_md(res))
    if a.ci and not all(f["exito"] for f in filas):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
