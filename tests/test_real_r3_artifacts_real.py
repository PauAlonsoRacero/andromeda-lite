"""R3 · artifacts_real en --fake: el oráculo crea los artefactos, se verifican por contenido (docx/pptx/xlsx/pdf/html), importadores y límites con archivos reales."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_artifacts_real_fake_quick(tmp_path):
    env = {**os.environ, "PYTHONPATH": f"{ROOT / 'backend'}{os.pathsep}{ROOT}", "PYTHONDONTWRITEBYTECODE": "1"}
    p = subprocess.run([sys.executable, "-B", "-m", "scripts.real.artifacts_real", "--fake", "--profile", "quick", "--out", str(tmp_path)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=85)
    assert p.returncode == 0, p.stdout[-400:] + p.stderr[-600:]
    cases = [json.loads(x) for x in (tmp_path / "artifacts_real.jsonl").read_text(encoding="utf-8").splitlines()]
    ids = {c["case_id"] for c in cases}
    for must in ("doc_tabla#0:docx", "deck8#0:pptx", "hoja_formulas#0:xlsx", "doc_tabla#0:pdf", "pagina#0:html", "datos_duckdb#0:json", "imp_xlsx_formulas", "imp_lim_bomba_zip", "imp_lim_xxe", "imp_lim_pdf_cifrado", "imp_csv_inyeccion_de_formulas", "humo_agente_http"):
        assert must in ids, must
    assert not [c["case_id"] for c in cases if c["ok"] is False]
    docx = next(c for c in cases if c["case_id"] == "doc_tabla#0:docx")
    raw = json.loads(docx["raw"])
    assert {k["check"] for k in raw["checks"]} >= {"docx_tabla_con_filas", "textos_pedidos_en_el_archivo", "importa_de_vuelta_docx"}
    md = (tmp_path / "artifacts_real.md").read_text(encoding="utf-8")
    assert "Hallazgos y qué mejorar" in md and "Importadores y límites" in md
