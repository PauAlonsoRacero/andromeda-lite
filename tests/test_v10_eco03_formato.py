"""ECO-03: formato técnico de plugin y skill — validador con casos válidos e inválidos y compatibilidad con los plugins existentes."""
import json
import textwrap
from pathlib import Path

import pytest

from app.skills.plugin_spec import validate_plugin

ROOT = Path(__file__).resolve().parents[1]
PLUG = ROOT / "config" / "plugins"
SKILL = "---\nname: {n}\ndescription: Hace algo concreto. Úsala cuando el usuario pida algo concreto.\nlicense: MIT\n---\n# {n}\n\nPasos.\n"


def _plugin(tmp_path, yaml_text, skills=("hola",), name="demo"):
    d = tmp_path / name
    d.mkdir()
    (d / "plugin.yaml").write_text(textwrap.dedent(yaml_text), encoding="utf-8")
    for s in skills:
        (d / "skills" / s).mkdir(parents=True)
        (d / "skills" / s / "SKILL.md").write_text(SKILL.format(n=s), encoding="utf-8")
    return d


def test_todos_los_plugins_existentes_siguen_siendo_validos():
    """Compatibilidad: ningún plugin de Andromeda incluido pasa a tener errores (los avisos están permitidos)."""
    mal = {}
    for d in sorted(PLUG.iterdir()):
        if d.is_dir() and (d / "plugin.yaml").exists():
            r = validate_plugin(d)
            if not r["ok"]:
                mal[d.name] = r["errors"]
    assert not mal, mal


def test_plugin_andromeda_valido(tmp_path):
    d = _plugin(tmp_path, """\
        id: demo
        name: Demo
        description: Un plugin de prueba.
        version: 1.2.0
        modes: [chat, code]
        connectors: []
        cli: [git]
        runtimes: [python]
        license: MIT
        origin: local
        """)
    r = validate_plugin(d)
    assert r["ok"], r["errors"]
    assert r["format"] == "andromeda" and r["skills"]["hola"]["ok"]


@pytest.mark.parametrize("yaml_text,campo", [
    ("name: Sin id\ndescription: x\n", "id"),
    ("id: Mal Id\nname: x\ndescription: x\n", "id"),
    ("id: demo\nname: x\ndescription: x\nmodes: [chat, web]\n", "modes"),
    ("id: demo\nname: x\ndescription: x\nconnectors: playwright\n", "connectors"),
    ("id: demo\nname: x\ndescription: x\ndefault_enabled: quizás\n", "default_enabled"),
    ("id: demo\nname: x\ndescription: x\nruntimes: [cobol]\n", "runtimes"),
    ("id: otro\nname: x\ndescription: x\n", "id"),                      # el id debe ser el de la carpeta
    ("- esto no es un mapa\n", "plugin.yaml"),
])
def test_plugin_invalido_con_mensaje_util(tmp_path, yaml_text, campo):
    d = _plugin(tmp_path, yaml_text)
    r = validate_plugin(d)
    assert not r["ok"]
    assert any(campo in e for e in r["errors"]), r["errors"]
    assert all(len(e) > 20 for e in r["errors"]), "los mensajes deben explicar, no solo nombrar el campo"


def test_avisos_no_bloquean(tmp_path):
    d = _plugin(tmp_path, "id: demo\nname: Demo\ndescription: x\nversion: uno\nclave_rara: 1\n")
    r = validate_plugin(d)
    assert r["ok"]
    assert any("version" in w for w in r["warnings"]) and any("clave_rara" in w for w in r["warnings"])


def test_scripts_sin_runtimes_declarados_avisan(tmp_path):
    d = _plugin(tmp_path, "id: demo\nname: Demo\ndescription: x\n")
    (d / "skills" / "hola" / "scripts").mkdir()
    (d / "skills" / "hola" / "scripts" / "run.py").write_text("print(1)\n", encoding="utf-8")
    r = validate_plugin(d)
    assert any("runtimes" in w for w in r["warnings"])


def test_skill_invalida_dentro_del_plugin_se_reporta_por_skill(tmp_path):
    d = _plugin(tmp_path, "id: demo\nname: Demo\ndescription: x\n")
    (d / "skills" / "mala").mkdir()
    (d / "skills" / "mala" / "SKILL.md").write_text("sin frontmatter", encoding="utf-8")
    r = validate_plugin(d)
    assert not r["ok"] and not r["skills"]["mala"]["ok"] and r["skills"]["hola"]["ok"]
    assert any("mala" in e for e in r["errors"])


def test_sin_manifiesto(tmp_path):
    (tmp_path / "vacio").mkdir()
    r = validate_plugin(tmp_path / "vacio")
    assert not r["ok"] and r["format"] is None and "plugin.yaml" in r["errors"][0]


def test_formato_claude(tmp_path):
    d = tmp_path / "pc"
    (d / ".claude-plugin").mkdir(parents=True)
    (d / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "pc", "version": "1.0.0", "description": "x"}), encoding="utf-8")
    assert validate_plugin(d)["ok"]
    (d / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": "1"}), encoding="utf-8")
    r = validate_plugin(d)
    assert not r["ok"] and any("name" in e for e in r["errors"])
    (d / ".claude-plugin" / "plugin.json").write_text("{no json", encoding="utf-8")
    assert not validate_plugin(d)["ok"]


def test_cli_validate_plugin(tmp_path, capsys):
    from app.skills.__main__ import main
    d = _plugin(tmp_path, "id: demo\nname: Demo\ndescription: x\n")
    assert main(["validate-plugin", str(d)]) == 0
    assert "OK" in capsys.readouterr().out
    assert main(["validate-plugin", str(tmp_path / "nada")]) == 1


def test_guia_publicada():
    g = (ROOT / "docs" / "guia-plugins-y-skills.md").read_text(encoding="utf-8")
    for clave in ("plugin.yaml", "SKILL.md", "runtimes", "license", "metadata", "validate-plugin"):
        assert clave in g, clave


def test_skills_de_plugins_andromeda_siguen_la_plantilla():
    """ECO-03: las 25 skills de los plugins propios cumplen el lint estricto de plantilla y licencia (las de Claude, de terceros, no)."""
    from app.skills.lint import has_errors, lint_folder
    malas = {}
    n = 0
    for md in sorted(PLUG.glob("*/skills/*/SKILL.md")):
        if md.parts[-4] == "claude":
            continue
        n += 1
        f = lint_folder(md.parent, strict=True, plantilla=True)
        if has_errors(f):
            malas[md.parent.name] = [str(x) for x in f if x.level == "error"]
    assert n >= 25 and not malas, malas
