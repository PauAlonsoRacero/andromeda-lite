"""23-dic: un LLM distinto por nivel de potencia, el mejor de los instalados, y «Máximo» elegible si su modelo cabe en memoria."""
from types import SimpleNamespace

import pytest

from app.core.linear_orchestrator import decide_power, hardware_max_level
from app.specialists.registry import SpecialistRegistry
from tests.test_agent_loop import _client

GB = 10 ** 9
MAC_48 = SimpleNamespace(total_vram_gb=37.4, ram_total_gb=48.0, max_tier=3)
FICHAS = [{"name": n, "size": int(s * GB), "capabilities": c} for n, s, c in (
    ("phi3.5:3.8b", 2.2, ["completion"]), ("gemma4:12b", 7.6, ["completion", "vision", "tools"]),
    ("lfm2.5:24b", 14.4, ["completion", "tools"]), ("gemma4:26b", 16.1, ["completion", "tools"]),
    ("nemotron-3.5-lightning:30b", 19.1, ["completion", "tools"]), ("flint:40b", 22.6, ["completion", "tools"]),
    ("bge-m3:latest", 1.2, ["embedding"]))]
ESPERADO = ["gemma4:12b", "gemma4:26b", "nemotron-3.5-lightning:30b", "flint:40b"]


@pytest.fixture
def reg(tmp_path, monkeypatch):
    import app.core.inference_tuning as it
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(it, "_CURRENT_HARDWARE", None)
    r = SpecialistRegistry("config/specialists.yaml")

    def instalar(modelos, hw=None):
        monkeypatch.setattr(it, "_CURRENT_HARDWARE", hw)
        nombres = [m["name"] if isinstance(m, dict) else m for m in modelos]
        r.set_available_models(nombres, [m for m in modelos if isinstance(m, dict)])
        r._auto_assign_tiers()                               # en la app el equipo no cambia; aquí sí, con los mismos modelos
        t = r.get_tiers("generalist")
        return [getattr(t, lv).model_name for lv in ("low", "mid", "high", "ultra")]
    r.instalar = instalar
    return r


def test_mac_de_48_gb_cuatro_modelos_distintos_y_maximo_elegible(reg):
    assert reg.instalar(FICHAS, MAC_48) == ESPERADO
    tiers = reg.get_tiers("generalist")
    assert hardware_max_level(MAC_48, tiers) == "ultra"
    assert decide_power("hola", user_choice="ultra", hardware_max_level=hardware_max_level(MAC_48, tiers)).level == "ultra"
    assert tiers.best_for_power(4, 3, 37.4 * 0.8).model_name == "flint:40b"


def test_sin_tamano_real_un_modelo_grande_del_catalogo_tambien_cabe(reg):
    assert reg.instalar([f["name"] for f in FICHAS], MAC_48)[3] == "flint:40b"


def test_lo_que_no_cabe_no_ocupa_ningun_nivel(reg):
    mac16 = SimpleNamespace(total_vram_gb=12.0, ram_total_gb=16.0, max_tier=2)
    assert set(reg.instalar(FICHAS, mac16)) == {"phi3.5:3.8b", "gemma4:12b"}
    assert hardware_max_level(mac16, reg.get_tiers("generalist")) == "ultra"
    mac8 = SimpleNamespace(total_vram_gb=1.0, ram_total_gb=2.0, max_tier=1)
    assert set(reg.instalar(FICHAS, mac8)) == {"phi3.5:3.8b"}
    assert hardware_max_level(mac8, reg.get_tiers("generalist")) == "low"


@pytest.mark.parametrize("modelos,niveles", [
    (["a:4b"], ["a:4b"] * 4),
    (["a:4b", "b:12b"], ["a:4b", "b:12b", "b:12b", "b:12b"]),
    (["a:4b", "b:30b"], ["a:4b", "a:4b", "b:30b", "b:30b"]),
    (["a:4b", "b:12b", "c:30b"], ["a:4b", "b:12b", "c:30b", "c:30b"]),
    (["a:4b", "b:30b", "c:70b"], ["a:4b", "a:4b", "b:30b", "c:70b"]),
    (["a:1b", "b:4b", "c:7b", "d:14b", "e:30b", "f:70b"], ["c:7b", "d:14b", "e:30b", "f:70b"]),
])
def test_reparto_segun_cuantos_modelos_haya(reg, modelos, niveles):
    assert reg.instalar(modelos) == niveles


def test_fijar_un_nivel_a_mano_no_repite_el_modelo_en_los_automaticos(reg):
    reg.instalar(FICHAS, MAC_48)
    tiers = reg.get_tiers("generalist")
    tiers.ultra = reg.build_level("ultra", "nemotron-3.5-lightning:30b", reg._MANUAL_DESC)
    reg._auto_assign_tiers()
    modelos = [getattr(tiers, lv).model_name for lv in ("low", "mid", "high", "ultra")]
    assert modelos[3] == "nemotron-3.5-lightning:30b" and len(set(modelos)) == 4


def test_la_api_da_los_cuatro_niveles_como_disponibles(tmp_path, monkeypatch):
    import app.core.inference_tuning as it
    import app.routes.models as rm

    async def sin_red(_app):
        return []
    monkeypatch.setattr(rm, "refresh_available_models", sin_red)
    with _client(tmp_path, monkeypatch) as c:
        hw = c.app.state.hardware
        hw.total_vram_gb, hw.ram_total_gb, hw.max_tier = 37.4, 48.0, 3
        monkeypatch.setattr(it, "_CURRENT_HARDWARE", hw)
        c.app.state.registry.set_available_models([f["name"] for f in FICHAS], FICHAS)
        d = c.get("/api/models/levels/generalist").json()["levels"]
        assert [d[lv]["model_name"] for lv in ("low", "mid", "high", "ultra")] == ESPERADO
        assert all(v["available"] and v["installed"] for v in d.values())
