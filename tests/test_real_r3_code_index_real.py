"""R3 · code_index_real en --fake: 30 preguntas del banco + 20 nuevas, métodos con embeddings simulados, recomendación sobre ANDROMEDA_CODE_INDEX."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_code_index_real_fake_quick(tmp_path):
    env = {**os.environ, "PYTHONPATH": f"{ROOT / 'backend'}{os.pathsep}{ROOT}", "PYTHONDONTWRITEBYTECODE": "1"}
    p = subprocess.run([sys.executable, "-B", "-m", "scripts.real.code_index_real", "--fake", "--profile", "quick", "--out", str(tmp_path)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=55)
    assert p.returncode in (0, 1), p.stderr[-600:]
    cases = [json.loads(x) for x in (tmp_path / "code_index_real.jsonl").read_text(encoding="utf-8").splitlines()]
    assert cases
    methods = {c["tags"].get("group") for c in cases}
    assert len(methods) >= 4, methods
    assert any(c["case_id"].startswith(("C", "c")) or "C01" in c["case_id"] for c in cases)
    md = (tmp_path / "code_index_real.md").read_text(encoding="utf-8")
    assert "ANDROMEDA_CODE_INDEX" in md and "Hallazgos y qué mejorar" in md
