"""UX-012: asignar un modelo a un nivel de Potencia respeta los tiers (API 422 con motivo) y se conserva tras reiniciar."""
from tests.test_agent_loop import _client

MODELOS = {"qwen3:1.7b", "qwen3:8b", "qwen3:32b", "llama3.1:70b", "nomic-embed-text"}


def _prep(c):
    reg = c.app.state.registry
    reg._available_models = set(MODELOS)
    hw = c.app.state.hardware
    hw.total_vram_gb, hw.max_tier = 200.0, 4
    return reg


def _spec(c):
    return next(iter(c.app.state.registry._profiles))


def test_niveles_listan_solo_candidatos_del_tier_permitido(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        _prep(c)
        sid = _spec(c)
        d = c.get(f"/api/power/levels/{sid}").json()["levels"]
        assert d["low"]["allowed_tiers"] == [1] and d["ultra"]["allowed_tiers"] == [4]
        assert all(m["tier"] == 1 for m in d["low"]["candidates"])
        assert all(m["tier"] == 4 for m in d["ultra"]["candidates"])
        assert all("embed" not in m["model"] for lv in d.values() for m in lv["candidates"] + lv["rejected"])
        assert any(m["reason"] == "tier" for m in d["low"]["rejected"])


def test_asignar_un_t3_a_rapido_da_422_con_motivo(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        _prep(c)
        sid = _spec(c)
        r = c.put(f"/api/power/levels/{sid}/low", json={"model": "qwen3:32b"})
        assert r.status_code == 422 and r.json()["reason"] == "tier" and r.json()["allowed_tiers"] == [1]
        assert c.put(f"/api/power/levels/{sid}/low", json={"model": "no-existe:1b"}).json()["reason"] == "not_installed"
        assert c.put(f"/api/power/levels/{sid}/nivel", json={"model": "qwen3:1.7b"}).status_code == 422
        assert c.put("/api/power/levels/nadie/low", json={"model": "qwen3:1.7b"}).status_code == 404


def test_memoria_insuficiente_da_422(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        reg = _prep(c)
        c.app.state.hardware.total_vram_gb = 8.0
        sid = _spec(c)
        r = c.put(f"/api/power/levels/{sid}/ultra", json={"model": "llama3.1:70b"})
        assert r.status_code == 422 and r.json()["reason"] == "memory"
        assert reg is not None


def test_asignacion_valida_se_guarda_y_se_restaura(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        reg = _prep(c)
        sid = _spec(c)
        r = c.put(f"/api/power/levels/{sid}/low", json={"model": "qwen3:1.7b"})
        assert r.status_code == 200, r.text
        assert reg.get_tiers(sid).low.model_name == "qwen3:1.7b"
        assert c.get(f"/api/power/levels/{sid}").json()["levels"]["low"]["manual"] is True
    with _client(tmp_path, monkeypatch) as c2:
        assert c2.app.state.registry.get_tiers(sid).low.model_name == "qwen3:1.7b"
        _prep(c2)
        assert c2.delete(f"/api/power/levels/{sid}/low").status_code == 200
        assert c2.get(f"/api/power/levels/{sid}").json()["levels"]["low"]["manual"] is False


def test_pack_solo_si_falta_un_nivel_alcanzable(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as c:
        reg = _prep(c)
        assert c.get("/api/power/pack").json() == {"show": False, "missing": []}
        reg._available_models = {"qwen3:1.7b"}
        d = c.get("/api/power/pack").json()
        assert d["show"] and "high" in d["missing"]
        c.app.state.hardware.max_tier = 1                                  # equipo pequeño: solo cuenta el nivel rápido
        c.app.state.hardware.total_vram_gb = 4.0
        assert c.get("/api/power/pack").json()["show"] is False


def test_dos_perfiles_de_hardware_dan_asignaciones_distintas():
    from app.core import power_tiers as pt
    from app.routes.power import veredicto
    grande = {"model": "llama3.1:70b", "tier": 4, "caps": ["tools"], "vram_required_gb": 45.0, "params_b": 70}
    assert veredicto("ultra", grande, 128.0).ok
    assert veredicto("ultra", grande, 16.0).reason == "memory"
    assert pt.check("low", 3).reason == "tier"


def test_power_levels_jsx_filtra_y_muestra_el_motivo():
    """UX-012: PowerLevels.jsx solo ofrece candidatos permitidos y traduce el motivo del 422."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "frontend/src/components/PowerLevels.jsx").read_text(encoding="utf-8")
    assert "optionsFor(L())" in src and "reasonKey(r)" in src
    assert "axios.put(`/api/power/levels/" in src and "axios.delete(`/api/power/levels/" in src
