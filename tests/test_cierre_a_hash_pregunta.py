"""Cierre 9-dic · (2) la calibración depende de la pregunta de la decisión."""
import asyncio

from app.core import decide as D
from app.eval import calibration as C

OPC = ["rapida", "lenta"]


async def _gen(prompt, **_):
    labs = D.etiquetas(3)
    return {"top_logprobs": [{"token": labs[0], "logprob": -0.2}, {"token": labs[1], "logprob": -1.8}, {"token": labs[2], "logprob": -5.0}]}


def _dec(pregunta, **kw):
    return asyncio.run(D.decide("estado", pregunta, OPC, "medio", generate=_gen, caps=lambda b, m: True, model="m", quant="q", **kw))


def test_hash_distinto_por_pregunta_y_estable():
    L = D.etiquetas(3)
    a, b = D.hash_calibracion("m", "q", L, "¿qué ruta?"), D.hash_calibracion("m", "q", L, "¿qué voz?")
    assert a != b and a == D.hash_calibracion("m", "q", L, "  ¿qué   ruta? ")        # espacios normalizados
    assert D.hash_calibracion("m", "q", L) != a                                      # sin pregunta = hash antiguo


def test_decide_usa_el_hash_con_pregunta():
    r = _dec("¿qué ruta?")
    assert r["hash"] == D.hash_calibracion("m", "q", D.etiquetas(3), "¿qué ruta?")
    ok = _dec("¿qué ruta?", temperatura=2.0, hash_temperatura=r["hash"])
    assert ok["calibrada"] is True and ok["temperatura"] == 2.0


def test_calibracion_de_otra_pregunta_no_vale():
    h_otra = D.hash_calibracion("m", "q", D.etiquetas(3), "¿qué voz?")
    r = _dec("¿qué ruta?", temperatura=2.0, hash_temperatura=h_otra)
    assert r["calibrada"] is False and "pregunta" in r["motivo_sin_calibrar"]


def test_calibracion_antigua_sin_pregunta_queda_sin_calibrar_con_motivo_claro():
    legacy = D.hash_calibracion("m", "q", D.etiquetas(3))
    r = _dec("¿qué ruta?", temperatura=2.0, hash_temperatura=legacy)
    assert r["calibrada"] is False and "antigua" in r["motivo_sin_calibrar"] and "recalibra" in r["motivo_sin_calibrar"]
    assert r["opcion"] in OPC                                                       # la elección no cambia, solo la calibración


def test_store_por_pregunta(tmp_path):
    st = C.CalibrationStore(tmp_path / "c.json")
    L = D.etiquetas(3)
    muestras = [C.Muestra(logprobs={L[0]: -0.1, L[1]: -2.0, L[2]: -4.0}, verdadera=L[i % 2 if i % 5 else 1], particion="calibracion" if i % 2 else "test")
                for i in range(120)] if hasattr(C, "Muestra") else []
    rec = C.evaluar(muestras, L, model="m", quant="q", min_cal=5, min_test=5, pregunta="¿qué ruta?")
    assert rec["pregunta"] == "¿qué ruta?" and rec["hash"] == D.hash_calibracion("m", "q", L, "¿qué ruta?")
    st.guardar({**rec, "aceptada": True, "temperatura": 1.7})
    assert st.parametros("m", "q", 2, "¿qué ruta?")["temperatura"] == 1.7
    assert st.parametros("m", "q", 2, "¿qué voz?") == {} and st.parametros("m", "q", 2) == {}
