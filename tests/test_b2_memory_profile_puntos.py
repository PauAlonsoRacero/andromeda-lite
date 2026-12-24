"""Lote B2: memory_profile guarda VARIOS puntos (contexto → bytes) por modelo y no pisa el perfil del usuario."""
from __future__ import annotations

import json

import pytest

from app.core import memory_profile as mp

GIB = 1024 ** 3


@pytest.fixture(autouse=True)
def _limpio():
    mp.reset()
    mp.configure(None)
    yield
    mp.reset()


@pytest.fixture()
def disco(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANDROMEDA_ENVIRONMENT", "produccion")
    mp.reset()
    return tmp_path


def test_dos_contextos_se_guardan_los_dos():
    mp.observe("m:1", "d", 4096, 5.0e9)
    mp.observe("m:1", "d", 16384, 6.2e9)
    assert mp.measured_gib("m:1", ctx=4096) == round(5.0e9 / GIB, 2)
    assert mp.measured_gib("m:1", ctx=16384) == round(6.2e9 / GIB, 2)           # antes el segundo pisaba al primero


def test_dos_puntos_dan_pendiente_por_1000_tokens_y_base():
    mp.observe("m:1", "d", 4096, 5_000_000_000)
    mp.observe("m:1", "d", 16384, 5_000_000_000 + 12288 * 100_000)               # +100 000 bytes por token de contexto
    pend = mp.slope_gib_per_1k("m:1")
    assert pend == pytest.approx(1000 * 100_000 / GIB, rel=1e-6)
    base = mp.base_gib("m:1")                                                    # lo que ocuparía con contexto 0
    assert base == pytest.approx((5_000_000_000 - 4096 * 100_000) / GIB, rel=1e-6)


def test_con_un_solo_punto_no_hay_pendiente():
    mp.observe("m:1", "d", 4096, 5.0e9)
    assert mp.slope_gib_per_1k("m:1") is None and mp.base_gib("m:1") is None


def test_prediccion_interpola_entre_puntos_y_no_extrapola_sin_pedirlo():
    mp.observe("m:1", "d", 4096, 5_000_000_000)
    mp.observe("m:1", "d", 16384, 5_000_000_000 + 12288 * 100_000)
    medio = mp.predicted_gib("m:1", 8192)
    assert medio == pytest.approx((5_000_000_000 + 4096 * 100_000) / GIB, rel=1e-6)
    assert mp.predicted_gib("m:1", 65536) is None
    assert mp.predicted_gib("m:1", 65536, extrapolate=True) > medio


def test_estimate_gib_usa_medida_luego_prediccion_luego_catalogo():
    mp.observe("m:1", "d", 4096, 5_000_000_000)
    mp.observe("m:1", "d", 16384, 5_000_000_000 + 12288 * 100_000)
    assert mp.estimate_gib("m:1", lambda n: 99.0, ctx=4096) == round(5e9 / GIB, 2)
    assert mp.estimate_gib("m:1", lambda n: 99.0, ctx=8192) < 10                   # interpolado
    assert mp.estimate_gib("m:1", lambda n: 99.0, ctx=131072) == 99.0              # fuera de rango: catálogo
    assert mp.estimate_gib("otro:1", lambda n: 7.0) == 7.0


def test_cambio_de_digest_invalida_todos_los_puntos():
    mp.observe("m:1", "d1", 4096, 5.0e9)
    mp.observe("m:1", "d1", 16384, 6.0e9)
    mp.observe("m:1", "d2", 4096, 5.5e9)                                          # el modelo cambió
    assert mp.measured_gib("m:1", ctx=16384) is None
    assert mp.measured_gib("m:1", digest="d2", ctx=4096) == round(5.5e9 / GIB, 2)


def test_cambio_de_version_de_ollama_invalida():
    mp.set_ollama_version("0.13.3")
    mp.observe("m:1", "d", 4096, 5.0e9)
    mp.observe("m:1", "d", 16384, 6.0e9)
    mp.set_ollama_version("0.14.0")
    assert mp.measured_gib("m:1", ctx=4096) is None and mp.slope_gib_per_1k("m:1") is None
    mp.observe("m:1", "d", 4096, 5.2e9)                                           # se vuelve a medir con la versión nueva
    assert mp.measured_gib("m:1", ctx=4096) == round(5.2e9 / GIB, 2)
    assert mp.measured_gib("m:1", ctx=16384) is None                               # los puntos viejos no sobreviven


def test_sin_context_length_se_guarda_como_desconocido_no_como_0(disco):
    mp.observe("m:1", "d", None, 5.0e9)
    mp.observe("m:2", "d", 0, 4.0e9)
    datos = json.loads((disco / "model_footprints.json").read_text())
    assert list(datos["modelos"]["m:1"]["puntos"]) == ["desconocido"]
    assert list(datos["modelos"]["m:2"]["puntos"]) == ["desconocido"]
    assert "0" not in datos["modelos"]["m:1"]["puntos"]
    assert mp.measured_gib("m:1") == round(5.0e9 / GIB, 2)                         # sin pedir contexto se usa la última medida


def test_un_punto_desconocido_no_entra_en_la_pendiente():
    mp.observe("m:1", "d", None, 5.0e9)
    mp.observe("m:1", "d", 4096, 5.0e9)
    assert mp.slope_gib_per_1k("m:1") is None


def test_el_formato_nuevo_guarda_digest_version_y_puntos(disco):
    mp.set_ollama_version("0.14.0")
    mp.observe("m:1", "dg", 4096, 5.0e9)
    e = json.loads((disco / "model_footprints.json").read_text())["modelos"]["m:1"]
    assert e["digest"] == "dg" and e["version"] == "0.14.0" and e["puntos"] == {"4096": 5_000_000_000}


def test_se_recupera_del_disco_con_todos_los_puntos(disco):
    mp.observe("m:1", "d", 4096, 5.0e9)
    mp.observe("m:1", "d", 16384, 6.0e9)
    mp.reset()
    assert mp.measured_gib("m:1", ctx=4096) is not None and mp.measured_gib("m:1", ctx=16384) is not None


# ── migración desde el formato antiguo ──────────────────────────────────────
ANTIGUO = {"modelos": {"qwen3:8b": {"digest": "abc", "ctx": 16384, "version": "0.13.3", "bytes": 6_000_000_000, "t": 1},
                       "gemma3:4b": {"digest": "e", "ctx": 0, "version": "", "bytes": 4_000_000_000, "t": 2}}}


def test_migra_el_formato_antiguo_sin_perder_datos_y_hace_copia(disco):
    (disco / "memory_profile.json").write_text(json.dumps(ANTIGUO))
    mp.reset()
    assert mp.measured_gib("qwen3:8b", digest="abc", ctx=16384) == round(6e9 / GIB, 2)
    assert mp.measured_gib("gemma3:4b") == round(4e9 / GIB, 2)
    nuevo = json.loads((disco / "model_footprints.json").read_text())
    assert nuevo["modelos"]["gemma3:4b"]["puntos"] == {"desconocido": 4_000_000_000}
    assert list(disco.glob("memory_profile.json.bak-*")), "debe quedar copia de seguridad del fichero antiguo"


def test_la_migracion_no_toca_el_perfil_del_usuario(disco):
    """El fichero antiguo se llamaba igual que el perfil de memoria del usuario: lo suyo se conserva."""
    mezcla = {"facts": {"nombre": "Pau"}, "manual": "me gusta Python", "updated_at": "x", **ANTIGUO}
    (disco / "memory_profile.json").write_text(json.dumps(mezcla))
    mp.reset()
    mp.measured_gib("qwen3:8b")                                                    # fuerza la carga
    resto = json.loads((disco / "memory_profile.json").read_text())
    assert resto["facts"] == {"nombre": "Pau"} and resto["manual"] == "me gusta Python" and "modelos" not in resto


def test_si_el_fichero_antiguo_solo_tenia_huellas_se_retira(disco):
    (disco / "memory_profile.json").write_text(json.dumps(ANTIGUO))
    mp.reset()
    mp.measured_gib("qwen3:8b")
    assert not (disco / "memory_profile.json").exists()                            # solo era nuestro: el perfil del usuario lo recrea él


def test_ya_no_escribe_nunca_en_memory_profile_json(disco):
    mp.observe("m:1", "d", 4096, 5.0e9)
    assert not (disco / "memory_profile.json").exists()
    assert (disco / "model_footprints.json").exists()


def test_fichero_corrupto_no_rompe(disco):
    (disco / "model_footprints.json").write_text("{no es json")
    mp.reset()
    assert mp.measured_gib("m:1") is None
    mp.observe("m:1", "d", 4096, 5.0e9)
    assert mp.measured_gib("m:1", ctx=4096) is not None
