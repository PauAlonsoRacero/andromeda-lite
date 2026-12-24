"""R3 · llamacpp_real: la política se comprueba siempre; sin llama-server/GGUF sale con código 2 explicando cómo instalarlo."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_llamacpp_real_politica_y_codigo_2(tmp_path):
    env = {**os.environ, "PYTHONPATH": f"{ROOT / 'backend'}{os.pathsep}{ROOT}", "PYTHONDONTWRITEBYTECODE": "1"}
    p = subprocess.run([sys.executable, "-B", "-m", "scripts.real.llamacpp_real", "--fake", "--out", str(tmp_path)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=55)
    cases = [json.loads(x) for x in (tmp_path / "llamacpp_real.jsonl").read_text(encoding="utf-8").splitlines()]
    pol = [c for c in cases if c["tags"].get("group") == "politica"]
    assert len(pol) >= 10 and all(c["ok"] for c in pol), [c["case_id"] for c in pol if not c["ok"]]
    if not shutil.which("llama-server"):
        assert p.returncode == 2
        assert "brew install llama.cpp" in p.stderr
        assert any(c["case_id"] == "reales_omitidos" and c["ok"] is None for c in cases)
    assert (tmp_path / "llamacpp_real.md").exists() and (tmp_path / "llamacpp_real.summary.json").exists()
