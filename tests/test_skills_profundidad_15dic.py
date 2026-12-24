"""Profundidad de skills por modelo y potencia (15-dic, petición de Pau: «como Opus en high o Sonnet en low»).

La misma skill entra más corta con un modelo pequeño o con potencia «Rápido» y más completa con un modelo grande o con «Máximo».
Comprueba: nivel por tamaño declarado y potencia; selección de secciones; compatibilidad (skill sin secciones = igual que antes);
body_for con modelo y potencia; use_skill con la potencia del turno; linter que mide la variante más larga; y el gate que sigue
viendo la lectura completa.
"""
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.skills import depth, lint
from app.skills.loader import SkillRegistry

ROOT = Path(__file__).resolve().parents[1]

CUERPO = """Procedimiento normal.

1. Paso uno.
2. Paso dos.

## Ejemplo
Ejemplo largo.

## Versión compacta
Solo lo esencial en tres líneas.

## Ampliación
Casos difíciles y comprobaciones extra.

## Cuándo no usarla
Nunca.

## Formato de salida
Lista.

## Verificación
Comprueba.
"""


@pytest.mark.parametrize("model,esperado", [
    ("gemma4:e2b", 2.0), ("qwen3:4b", 4.0), ("qwen3:30b-a3b", 30.0), ("flint:40b", 40.0), ("llama3.2:3b-instruct-q4_K_M", 3.0),
    ("gpt-oss:20b", 20.0), ("inkling-2-mini", None), ("", None), (None, None), ("mistral:latest", None),
])
def test_tamano_declarado_en_el_nombre(model, esperado):
    assert depth.params_b(model) == esperado


@pytest.mark.parametrize("model,power,nivel", [
    ("qwen3:4b", None, "compacto"), ("qwen3:4b", "ultra", "estandar"), ("qwen3:4b", "low", "compacto"),
    ("gemma4:12b", "high", "estandar"), ("gemma4:12b", "low", "compacto"), ("gemma4:12b", "ultra", "completo"),
    ("flint:40b", "mid", "completo"), ("flint:40b", "low", "estandar"), ("flint:40b", "ultra", "completo"),
    (None, None, "estandar"), ("inkling-2-mini", "ultra", "completo"), (None, "LOW", "compacto"),
])
def test_nivel_por_modelo_y_potencia(model, power, nivel):
    assert depth.level_for(model, power) == nivel


def test_seleccion_de_secciones():
    c = depth.select_body(CUERPO, "compacto")
    assert "Solo lo esencial" in c and "Paso uno" not in c and "Ejemplo largo" not in c and "Casos difíciles" not in c
    assert all(f"## {t}" in c for t in depth.PLANTILLA) and "## Versión compacta" not in c
    e = depth.select_body(CUERPO, "estandar")
    assert "Paso uno" in e and "Ejemplo largo" in e and "Solo lo esencial" not in e and "Casos difíciles" not in e
    f = depth.select_body(CUERPO, "completo")
    assert "Paso uno" in f and "Casos difíciles" in f and "Solo lo esencial" not in f
    assert len(c) < len(e) < len(f) and depth.largest(CUERPO) == f


def test_sin_secciones_de_nivel_no_cambia_nada():
    plano = "Haz esto.\n\n## Ejemplo\nUno.\n\n## Verificación\nBien.\n"
    for n in depth.NIVELES:
        assert depth.select_body(plano, n) == plano
    # Solo ampliación: el compacto cae al estándar (no hay versión compacta que poner).
    solo_amp = "Haz esto.\n\n## Ampliación\nMás.\n"
    assert depth.select_body(solo_amp, "compacto") == depth.select_body(solo_amp, "estandar") == "Haz esto.\n"


def _reg(tmp_path, cuerpo=CUERPO):
    d = tmp_path / "skills" / "prueba-niveles"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: prueba-niveles\ndescription: Prueba de niveles. Úsala cuando haya que probar.\n"
                                "license: MIT\n---\n" + cuerpo, encoding="utf-8")
    return SkillRegistry(tmp_path / "skills")


def test_body_for_con_modelo_y_potencia(tmp_path):
    reg = _reg(tmp_path)
    sk = reg.get("prueba-niveles")
    assert "Solo lo esencial" in reg.body_for(sk, model="qwen3:4b")[0]
    assert "Casos difíciles" in reg.body_for(sk, model="flint:40b")[0]
    assert "Casos difíciles" in reg.body_for(sk, model="gemma4:12b", power="ultra")[0]
    est = reg.body_for(sk)[0]                                    # sin modelo ni potencia: estándar
    assert "Paso uno" in est and "Casos difíciles" not in est and "Solo lo esencial" not in est


def test_use_skill_respeta_la_potencia_del_turno(tmp_path):
    from app.agent.skill_tools import _use_skill
    reg = _reg(tmp_path)
    ctx = SimpleNamespace(extra={"skill_registry": reg, "skill_model": "gemma4:12b", "skill_power": "low"}, workspace=None)
    out = _use_skill(ctx, {"name": "prueba-niveles"})
    assert "Solo lo esencial" in out and "Paso uno" not in out
    ctx2 = SimpleNamespace(extra={"skill_registry": reg, "skill_model": "gemma4:12b", "skill_power": "ultra"}, workspace=None)
    assert "Casos difíciles" in _use_skill(ctx2, {"name": "prueba-niveles"})


def test_linter_mide_la_variante_mas_larga(tmp_path):
    """La versión compacta no suma al presupuesto: nunca entra a la vez que la completa."""
    def lint_de(nombre, compacta, ampliacion):
        d = tmp_path / "s" / nombre
        d.mkdir(parents=True)
        cuerpo = (f"Corto.\n\n## Versión compacta\n{compacta}\n\n## Ampliación\n{ampliacion}\n\n## Cuándo no usarla\nX.\n\n"
                  "## Formato de salida\nY.\n\n## Verificación\nZ.\n")
        (d / "SKILL.md").write_text(f"---\nname: {nombre}\ndescription: Prueba. Úsala cuando haga falta.\nlicense: MIT\n---\n" + cuerpo,
                                    encoding="utf-8")
        return [h for h in lint.lint_folder(d, strict=True, plantilla=True) if h.rule in ("cuerpo", "presupuesto")]
    # ≈ 840 + 840 tokens: la suma pasaría de 1.500, pero ninguna variante lo hace.
    assert lint_de("cabe", "corta " * 560, "larga " * 560) == []
    # La completa sola ya se pasa: error.
    assert any(h.level == "error" for h in lint_de("no-cabe", "corta", "larga " * 1500))


def test_gate_ve_la_lectura_completa_con_niveles(tmp_path):
    from eval import skills_gate as g
    reg = _reg(tmp_path)
    texto, _ = reg.body_for(reg.get("prueba-niveles"))
    assert g.read_complete(reg, "prueba-niveles", {"type": "skill_load", "id": "prueba-niveles", "text": "[Skill]\n" + texto})
    assert not g.read_complete(reg, "prueba-niveles", {"type": "skill_load", "id": "prueba-niveles", "text": "otra cosa"})


def test_gate_acepta_la_variante_de_un_modelo_pequeno(tmp_path):
    from eval import skills_gate as g
    reg = _reg(tmp_path)
    compacta, _ = reg.body_for(reg.get("prueba-niveles"), model="qwen3:4b")
    assert g.read_complete(reg, "prueba-niveles", {"type": "skill_load", "id": "prueba-niveles", "text": compacta})
