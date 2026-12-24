"""R3 · install_real y mcp_real SIN modelo: se ejecutan de verdad (HOME temporal, paquetes de ejemplo, MCP de juguete)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(mod: str, out: Path, timeout: int = 58):
    env = {**os.environ, "PYTHONPATH": f"{ROOT / 'backend'}{os.pathsep}{ROOT}", "PYTHONDONTWRITEBYTECODE": "1"}
    p = subprocess.run([sys.executable, "-B", "-m", f"scripts.real.{mod}", "--out", str(out)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=timeout)
    return p, [json.loads(x) for x in (out / f"{mod}.jsonl").read_text(encoding="utf-8").splitlines()]


def test_install_real(tmp_path):
    p, cases = _run("install_real", tmp_path)
    assert p.returncode == 0, p.stdout[-500:] + p.stderr[-500:]
    ids = {c["case_id"] for c in cases}
    assert len(cases) >= 30
    assert [c["case_id"] for c in cases if c["ok"] is False] == []
    assert any("kill" in i or "9" in i for i in ids) and any("zip" in i for i in ids) and any("symlink" in i or "enlace" in i for i in ids)
    assert "Hallazgos y qué mejorar" in (tmp_path / "install_real.md").read_text(encoding="utf-8")


def test_mcp_real(tmp_path):
    p, cases = _run("mcp_real", tmp_path)
    assert p.returncode == 0, [c for c in cases if c["ok"] is False] or p.stderr[-500:]
    assert len(cases) >= 15
    assert [c["case_id"] for c in cases if c["ok"] is False] == []
    ids = " ".join(c["case_id"] for c in cases)
    for w in ("timeout", "huge", "injection", "rugpull", "data_refresh"):
        assert w in ids, w
    assert "Hallazgos y qué mejorar" in (tmp_path / "mcp_real.md").read_text(encoding="utf-8")
