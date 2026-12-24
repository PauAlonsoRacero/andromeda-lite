"""CC-11 (C4): las skills de fábrica por tipo de artefacto (hoja, documento, presentación, página, gráfico) ya existen y llevan evals.
Aquí se VERIFICA, sin modelo: (a) cada una tiene suite de evals y el selector REAL la activa solo cuando toca; (b) los ejemplos JSON
de sus instrucciones cumplen el esquema real de docgen / el parser real de `chartspec.js`; (c) los límites que cita la guía de
gráficos son los de `CHART_LIMITS`. La mejora de éxito con/sin skill (aceptación de la ficha) necesita un modelo real: NO se mide aquí."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / "config" / "skills"
FABRICA = {"crear-xlsx": ".xlsx", "crear-docx": ".docx", "crear-pptx": ".pptx", "graficos-en-la-respuesta": None, "crear-pagina-web": None}


def _bloques(sid: str, lang: str = "json") -> list[str]:
    return re.findall(rf"```{lang}\n(.*?)\n```", (SK / sid / "SKILL.md").read_text(encoding="utf-8"), re.S)


def test_todas_las_skills_de_fabrica_existen_con_evals_y_activan_bien():
    from app.skills import evaluate
    from app.skills.loader import SkillRegistry
    reg = SkillRegistry(SK)
    reg.reload()
    for sid in FABRICA:
        assert (SK / sid / "SKILL.md").is_file(), sid
        cases = evaluate.load(sid)
        assert len(cases) >= 3 and any(not c["should_activate"] for c in cases), sid
        r = evaluate.activation(reg, sid, cases)
        assert r["activacion_correcta"] == 1.0 and r["falsos_positivos"] == 0, r


@pytest.mark.parametrize("sid", ["crear-xlsx", "crear-docx", "crear-pptx"])
def test_los_ejemplos_json_cumplen_el_esquema_real(sid):
    from app.core.docgen import pipeline, schemas
    ext = FABRICA[sid]
    bl = [b for b in _bloques(sid) if b.lstrip().startswith("{")]
    assert bl, sid
    for b in bl:
        spec = json.loads(b)
        assert schemas.validate(spec, pipeline.SCHEMA_FOR[ext]) == [], (sid, b[:80])


def test_el_ejemplo_de_hoja_se_renderiza_y_valida(tmp_path):
    from app.core.docgen import render
    from app.core.docgen.validate import validate_output
    spec = json.loads([b for b in _bloques("crear-xlsx") if b.lstrip().startswith("{")][-1])
    out = tmp_path / "e.xlsx"
    render.RENDERERS[".xlsx"](spec, out)
    assert validate_output(out) == []


@pytest.mark.skipif(shutil.which("node") is None, reason="sin node")
def test_el_grafico_de_ejemplo_y_los_limites_coinciden_con_chartspec_js():
    ej = _bloques("graficos-en-la-respuesta", "chart")
    assert ej
    js = (ROOT / "frontend" / "src" / "services" / "chartspec.js").as_uri()
    prog = ("import(process.argv[1]).then(m=>{const r=process.argv.slice(2).map(t=>m.parseChart(t).ok);"
            "console.log(JSON.stringify({r,l:m.CHART_LIMITS}))})")
    out = subprocess.run(["node", "-e", prog, js, *ej], capture_output=True, text=True, timeout=60, cwd=ROOT)
    assert out.returncode == 0, out.stderr
    d = json.loads(out.stdout)
    assert all(d["r"]), "el ejemplo de la skill no pasa el parser real"
    texto = (SK / "graficos-en-la-respuesta" / "SKILL.md").read_text(encoding="utf-8")
    L = d["l"]
    for frag in (f"Hasta {L['series']} series y {L['labels']} etiquetas", f"hasta {L['slices']} sectores", f"hasta {L['points']})"):
        assert frag in texto, f"la guía ya no coincide con CHART_LIMITS: {frag}"
