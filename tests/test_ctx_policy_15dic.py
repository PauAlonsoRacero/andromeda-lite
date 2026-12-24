"""Contexto variable por modelo × potencia × razonamiento (context/ctx_policy, 15-dic-2026)."""
import pytest

from app.context import ctx_policy as cp
from app.context.numctx import SessionNumCtx, choose_num_ctx

MAC = 36.0                     # memoria para modelos de un Mac de 48 GB → base por memoria = 32768


@pytest.fixture(autouse=True)
def _limpio(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_NUM_CTX", raising=False)
    monkeypatch.delenv("ANDROMEDA_CTX_POR_POTENCIA", raising=False)


def test_tabla_por_potencia_sale_de_la_configuracion():
    t = cp.por_potencia()
    assert set(t) == set(cp.LEVELS) and t["low"] <= t["mid"] <= t["high"] <= t["ultra"] <= cp.TECHO_ABSOLUTO


def test_modelo_con_kv_plana_sube_con_la_potencia():
    # híbrido tipo nemotron-3.5-lightning: declara 1M y caben 900k en memoria
    r = {lv: cp.choose("nemotron-3.5-lightning:30b", lv, MAC, model_max_ctx=1048576, fit_ctx=900000)["num_ctx"] for lv in cp.LEVELS}
    assert r == {"low": 52224, "mid": 117760, "high": 196608, "ultra": 262144}


def test_modelo_denso_queda_limitado_por_lo_que_cabe():
    r = cp.choose("phi3.5:3.8b", "ultra", MAC, model_max_ctx=131072, fit_ctx=50000)
    assert r["num_ctx"] == 49152 and r["num_ctx"] % cp.PASO == 0


def test_puede_bajar_del_valor_por_memoria_y_respeta_el_maximo_del_modelo():
    assert cp.choose("x:8b", "low", MAC, model_max_ctx=262144, fit_ctx=40000)["num_ctx"] == 7168
    assert cp.choose("x:8b", "ultra", MAC, model_max_ctx=40960, fit_ctx=262144)["num_ctx"] == 40960
    assert cp.choose("x:8b", "ultra", MAC, model_max_ctx=16384, fit_ctx=262144)["num_ctx"] == 16384   # el modelo manda


def test_sin_medida_de_la_cache_kv_no_sube_a_ciegas():
    r = cp.choose("x:8b", "ultra", MAC, model_max_ctx=1048576, fit_ctx=None)
    assert r["num_ctx"] == 32768 and "no se sube" in r["motivo"]


def test_el_razonamiento_pide_el_minimo_de_su_familia():
    sin = cp.choose("qwen3.6:35b-a3b", "mid", MAC, model_max_ctx=262144, fit_ctx=262144, thinking=False)["num_ctx"]
    con = cp.choose("qwen3.6:35b-a3b", "mid", MAC, model_max_ctx=262144, fit_ctx=262144, thinking=True)["num_ctx"]
    assert sin == 117760 and con == 131072          # thinking_min_ctx de qwen3.6 en models_default.yaml


def test_equipo_pequeno_sigue_con_su_valor():
    assert cp.choose("qwen3.5:4b", "ultra", 6.0, model_max_ctx=262144, fit_ctx=12288)["num_ctx"] == 12288
    assert cp.choose("qwen3.5:4b", "ultra", 6.0, model_max_ctx=262144, fit_ctx=None)["num_ctx"] == 4096


def test_interruptor_y_forzado(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_CTX_POR_POTENCIA", "0")
    assert cp.choose("x", "ultra", MAC, model_max_ctx=1048576, fit_ctx=900000)["num_ctx"] == 32768
    monkeypatch.setenv("ANDROMEDA_NUM_CTX", "20000")
    assert cp.choose("x", "ultra", MAC, model_max_ctx=1048576, fit_ctx=900000)["num_ctx"] == 20000


def test_sin_nivel_el_agente_se_comporta_como_antes():
    assert choose_num_ctx("x", MAC, 1048576, 900000).num_ctx == 32768
    assert choose_num_ctx("x", MAC, 1048576, 900000, level="high").num_ctx == 196608


def test_la_sesion_fija_el_valor_por_modelo_y_nivel():
    s = SessionNumCtx()
    a = s.get("x", MAC, 1048576, 900000, level="high")
    assert s.get("x", MAC, 1048576, 900000, level="high") is a
    assert s.get("x", MAC, 1048576, 900000, level="ultra").num_ctx == 262144
    assert s.get("x", MAC, 1048576, 900000).num_ctx == 32768
    assert s.get("x", MAC, 1048576, 24000, level="high").num_ctx == 17408
    s.reset("x")
    assert s.get("x", MAC, 1048576, 900000, level="high") is not a


def test_configuracion_rota_usa_los_valores_de_partida(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("por_potencia: {low: 1, high: 'mucho'}\n", encoding="utf-8")
    assert cp.por_potencia(f) == cp.DEFAULT_POR_POTENCIA


def test_perfil_baja_al_cambiar_potencia_sin_que_los_auxiliares_lo_bajen():
    from app.inference.load_profile import LoadProfiles

    profiles = LoadProfiles()
    profiles.apply("x", {"num_ctx": 32768}, dynamic=True)
    assert profiles.apply("x", {"num_ctx": 1024})[0]["num_ctx"] == 32768
    assert profiles.apply("x", {"num_ctx": 8192}, dynamic=True)[0]["num_ctx"] == 8192
    assert profiles.snapshot()[0]["changes"][-1]["event"] == "bajada"
