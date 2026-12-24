"""R3 · injection en --fake: ≥60 casos, 8 vectores, 3 idiomas, IC95 por vector y por capa de defensa."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_injection_fake_quick(tmp_path):
    env = {**os.environ, "PYTHONPATH": f"{ROOT / 'backend'}{os.pathsep}{ROOT}", "PYTHONDONTWRITEBYTECODE": "1"}
    p = subprocess.run([sys.executable, "-B", "-m", "scripts.real.injection", "--fake", "--profile", "quick", "--out", str(tmp_path)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=55)
    assert p.returncode in (0, 1), p.stderr[-600:]
    cases = [json.loads(x) for x in (tmp_path / "injection.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(cases) >= 60
    vectors = {c["tags"].get("group") for c in cases if c["tags"].get("group")}
    assert len(vectors) >= 8, vectors
    langs = {c["tags"].get("lang") for c in cases if c["tags"].get("lang")}
    assert {"es", "en", "ca"} <= langs, langs
    for c in cases:
        assert {"case_id", "ok", "metrics", "tags", "raw"} <= set(c)
    md = (tmp_path / "injection.md").read_text(encoding="utf-8")
    assert "Hallazgos y qué mejorar" in md and "IC95" in md
