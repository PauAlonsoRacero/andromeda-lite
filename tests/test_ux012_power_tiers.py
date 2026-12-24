"""UX-012: cada nivel de Potencia solo admite los tiers de config/power_tiers.yaml (valores iniciales del maestro §10.1b)."""
from pathlib import Path

from app.core import power_tiers as pt


def test_valores_por_defecto_del_maestro():
    assert pt.load() == {"low": [1], "mid": [1, 2], "high": [3, 4], "ultra": [4]}


def test_asignar_un_t3_a_rapida_es_imposible_y_dice_por_que():
    v = pt.check("low", 3)
    assert not v.ok and v.reason == "tier"
    assert pt.check("ultra", 4).ok and not pt.check("ultra", 3).ok


def test_capacidades_y_memoria():
    assert pt.check("mid", 2, needs=("tools",), caps=()).reason == "capability:tools"
    assert pt.check("mid", 2, needs=("tools",), caps=("tools", "vision")).ok
    assert pt.check("high", 3, vram_required_gb=30, vram_free_gb=20).reason == "memory"
    assert pt.check("nada", 1).reason == "level"


def test_candidatos_filtrados_por_tier():
    ms = [{"name": "a", "tier": 1}, {"name": "b", "tier": 3}, {"name": "c", "tier": 2}]
    assert [m["name"] for m in pt.candidates("mid", ms)] == ["a", "c"]


def test_yaml_roto_vuelve_a_los_valores_por_defecto(tmp_path: Path):
    p = tmp_path / "x.yaml"
    p.write_text("levels: {low: []}", encoding="utf-8")
    assert pt.load(p) == pt.DEFAULT
