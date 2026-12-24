"""P42: linter (cada regla, bueno y malo), integradas sin errores, y evaluación de activación con ≥ 3 escenarios."""
import pytest

from app.skills.lint import has_errors, lint_all, lint_folder


def skill(tmp_path, name="mi-skill", desc="Resume documentos largos. Úsala cuando pidan un resumen.", body="1. Lee.\n2. Resume.",
          carpeta=None, extra=None):
    d = tmp_path / (carpeta or name)
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\n{body}\n", encoding="utf-8")
    for rel, txt in (extra or {}).items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(txt, encoding="utf-8")
    return d


def reglas(fs, nivel=None):
    return {(f.rule, f.level) for f in fs if nivel is None or f.level == nivel}


def test_skill_buena_sin_hallazgos(tmp_path):
    assert lint_folder(skill(tmp_path)) == []


@pytest.mark.parametrize("name,carpeta", [("Mi_Skill", "mi-skill"), ("otra", "mi-skill"), ("claude-helper", None),
                                          ("x" * 65, None)])
def test_name(tmp_path, name, carpeta):
    assert ("name", "error") in reglas(lint_folder(skill(tmp_path, name=name, carpeta=carpeta or name)))


def test_description_xml_y_vacia(tmp_path):
    assert ("description", "error") in reglas(lint_folder(skill(tmp_path, desc="Hace <b>cosas</b>. Úsala cuando quieras.")))
    assert ("description", "error") in reglas(lint_folder(skill(tmp_path, desc="''", carpeta="vacia", name="vacia")))


@pytest.mark.parametrize("desc", ["Puedes usarla para resumir cuando quieras.", "I can summarize docs when asked.",
                                  "Yo te ayudo a resumir cuando lo pidas."])
def test_description_tercera_persona(tmp_path, desc):
    assert ("description", "aviso") in reglas(lint_folder(skill(tmp_path, desc=desc)))


def test_description_sin_cuando(tmp_path):
    fs = lint_folder(skill(tmp_path, desc="Resume documentos largos en cinco puntos."))
    assert any("CUÁNDO" in f.message for f in fs)


def test_cuerpo_largo(tmp_path):
    assert ("cuerpo", "aviso") in reglas(lint_folder(skill(tmp_path, body="palabra " * 1600)))
    assert ("cuerpo", "error") in reglas(lint_folder(skill(tmp_path, body="palabra " * 2000), strict=True))
    assert ("cuerpo", "error") in reglas(lint_folder(skill(tmp_path, body="\n".join(["x"] * 600)), strict=True))


def test_referencias(tmp_path):
    ok = skill(tmp_path, body="Ver [guía](references/guia.md).", extra={"references/guia.md": "x"})
    assert lint_folder(ok) == []
    assert ("referencias", "error") in reglas(lint_folder(skill(tmp_path, name="rota", body="Ver references/falta.md")))
    assert ("referencias", "error") in reglas(lint_folder(skill(tmp_path, name="anidada", body="Ver references/a/b.md",
                                                                 extra={"references/a/b.md": "x"})))
    assert ("referencias", "error") in reglas(lint_folder(skill(tmp_path, name="fuera", body="Ver [x](../secreto.md)")))
    assert lint_folder(skill(tmp_path, name="url", body="Ver [web](https://example.org/a/b/c.md)")) == []


def test_script_no_mencionado(tmp_path):
    d = skill(tmp_path, extra={"scripts/run.py": "print(1)"})
    assert ("scripts", "aviso") in reglas(lint_folder(d))


def test_skills_integradas_sin_errores_ni_avisos():
    from pathlib import Path
    res = lint_all(Path(__file__).resolve().parents[1] / "config" / "skills", strict=True)
    assert not has_errors(res)
    assert not [str(f) for v in res.values() for f in v], res


def test_eval_activacion_minimo_tres_escenarios_y_sin_falsos_positivos():
    from app.skills.evaluate import run
    res = run()
    assert len(res) >= 21 and all(r["suficientes"] for r in res)
    assert sum(r["falsos_positivos"] for r in res) == 0
    assert sum(r["activacion_correcta"] for r in res) / len(res) >= 0.90          # medido: 0,947 (4 FN de 48, ver CHANGELOG)
