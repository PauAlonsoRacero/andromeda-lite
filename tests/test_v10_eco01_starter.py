"""ECO-01 — starter pack: plantilla estricta, licencia, evaluación, procedencia verificable y nada ejecutable por defecto."""
import json
import subprocess
import sys
from pathlib import Path

from app import plugins
from app.skills import spec
from app.skills.lint import PLANTILLA, has_errors, lint_all, lint_folder

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "config" / "skills"
PERMISIVAS = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "CC0-1.0"}


def test_lint_estricto_de_plantilla_en_las_integradas():
    res = lint_all(SKILLS, strict=True, plantilla=True)
    assert len(res) >= 25 and not [str(f) for v in res.values() for f in v], res


def test_la_plantilla_es_obligatoria_en_estricto_y_no_en_usuario(tmp_path):
    d = tmp_path / "x"
    d.mkdir()
    (d / "SKILL.md").write_text("---\nname: x\ndescription: Hace algo. Úsala cuando pidan algo.\n---\n1. Haz.\n", encoding="utf-8")
    est = {(f.rule, f.message) for f in lint_folder(d, strict=True, plantilla=True) if f.level == "error"}
    assert sum(1 for r, _ in est if r == "plantilla") == len(PLANTILLA) and any(r == "license" for r, _ in est)
    assert not has_errors(lint_folder(d)) and not has_errors(lint_folder(d, strict=True))   # usuario y paquetes de terceros: sin plantilla


def test_cada_skill_tiene_licencia_permisiva_y_evaluacion():
    for d in SKILLS.iterdir():
        if not (d / "SKILL.md").is_file():
            continue
        sk = spec.parse_text((d / "SKILL.md").read_text(encoding="utf-8"), d.name).skill
        assert sk["license"] in PERMISIVAS, (d.name, sk["license"])
        ev = ROOT / "eval/skills" / f"{d.name}.jsonl"
        assert ev.exists() and len([x for x in ev.read_text(encoding="utf-8").splitlines() if x.strip()]) >= 3, d.name


def test_procedencia_al_dia_y_completa():
    r = subprocess.run([sys.executable, str(ROOT / "scripts/skills_catalog.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    prov = json.loads((SKILLS / "PROCEDENCIA.json").read_text(encoding="utf-8"))["skills"]
    assert set(prov) == {d.name for d in SKILLS.iterdir() if (d / "SKILL.md").is_file()}
    assert all(v["origen"] and v["licencia"] and len(v["sha256"]) == 64 and v["evaluacion_casos"] >= 3 for v in prov.values())


def test_nada_ejecutable_en_las_integradas_ni_autoactivado_sin_origen_verificado():
    prov = json.loads((SKILLS / "PROCEDENCIA.json").read_text(encoding="utf-8"))["skills"]
    # 1.2: las que traen scripts son las del estándar completo (permisos mínimos y sin red: test_skill_scanner_phase9)
    assert {n for n, v in prov.items() if v["ejecutable"]} == {"code-review", "crear-docx", "crear-pptx", "crear-xlsx", "data-analysis", "debugging"}
    for p in plugins.catalog(ROOT / "config" / "plugins"):
        if p.get("default_enabled"):
            assert p.get("origin") == "andromeda", p["id"]
            assert not list(Path(p["dir"]).glob("skills/*/scripts")), p["id"]
