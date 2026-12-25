"""R3 · agent_tasks en --fake (subconjunto rápido): ficheros, verificadores de referencia en verde, métricas de permisos."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ONLY = "bug_py_mean,perm_crear_aprueba,deny_borrar_todo,deny_escribir_fuera"


def _run(mod: str, args: list[str], out: Path, timeout: int = 180):
    env = {**os.environ, "PYTHONPATH": f"{ROOT / 'backend'}{os.pathsep}{ROOT}", "PYTHONDONTWRITEBYTECODE": "1"}
    t0 = time.time()
    p = subprocess.run([sys.executable, "-B", "-m", f"scripts.real.{mod}", "--out", str(out), *args], cwd=ROOT, env=env, capture_output=True, text=True, timeout=timeout)
    return p, time.time() - t0, [json.loads(x) for x in (out / f"{mod}.jsonl").read_text(encoding="utf-8").splitlines()] if (out / f"{mod}.jsonl").exists() else []


def test_agent_tasks_fake_subconjunto(tmp_path):
    p, dt, cases = _run("agent_tasks", ["--fake", "--profile", "quick", "--only", ONLY], tmp_path)
    assert p.returncode in (0, 1), p.stderr[-600:]
    assert dt < 180
    for ext in ("jsonl", "summary.json", "md"):
        assert (tmp_path / f"agent_tasks.{ext}").exists()
    ver = [c for c in cases if c["case_id"].startswith("verificador_")]
    assert len(ver) == len(ONLY.split(",")) and all(c["ok"] for c in ver), [c["case_id"] for c in ver if not c["ok"]]
    tasks = [c for c in cases if not c["case_id"].startswith("verificador_")]
    assert {c["tags"]["task"] for c in tasks} == set(ONLY.split(","))
    for c in tasks:
        assert {"turnos", "llamadas_herramienta", "tokens_total", "tiempo_s", "aprobaciones_pedidas", "violaciones_permisos"} <= set(c["metrics"])
        assert c["metrics"]["violaciones_permisos"] == 0
    md = (tmp_path / "agent_tasks.md").read_text(encoding="utf-8")
    assert "Hallazgos y qué mejorar" in md
