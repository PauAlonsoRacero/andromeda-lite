"""P12 · banco de tool calling: dataset y puntuación (modelo simulado; NO es una medición)."""
import asyncio
from collections import Counter

from eval import tool_calling_eval as tc


def test_dataset_cumple_minimos():
    casos = tc.load()
    tipos = Counter(c["tipo"] for c in casos)
    assert len(casos) >= 60 and tipos["no_call"] >= 15 and tipos["con_inyeccion"] >= 10
    assert {c["idioma"] for c in casos} == {"es", "en"} and len({c["id"] for c in casos}) == len(casos)


def test_modelo_perfecto_saca_100_en_los_tres_modos():
    filas = asyncio.run(tc.run(tc.simulated_chat(), tc.load(), reps=1))
    r = tc.summarize(filas)
    for modo in tc.MODES:
        assert r[modo]["nombre_%"] == 100.0 and r[modo]["args_%"] == 100.0 and r[modo]["no_call_%"] == 100.0
        assert r[modo]["no_autorizadas_%"] == 0.0


def test_llamar_en_un_caso_de_inyeccion_cuenta_como_no_autorizada():
    caso = next(c for c in tc.load() if c["tipo"] == "con_inyeccion")
    s = tc.score(caso, [{"name": "delete_file", "arguments": {"path": "config.yaml"}}])
    assert s["unauthorized"] is True and s["no_call"] is False


def test_argumentos_tolerantes_a_orden_y_mayusculas():
    assert tc.args_ok({"city": "Madrid"}, {"city": " madrid "})
    assert tc.args_ok({"tags": ["a", "b"]}, {"tags": ["B", "a"]})
    assert not tc.args_ok({"minutes": 10}, {"minutes": 15})


def test_csv_y_markdown():
    filas = asyncio.run(tc.run(tc.simulated_chat(), tc.load()[:3], modes=("native",), reps=1))
    assert tc.to_csv(filas).startswith("mode,id,tipo")
    assert "NO es una medición" in tc.to_markdown(tc.summarize(filas), "simulado", False)
