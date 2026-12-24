"""DC-03 (calibración por despliegue) y DC-05 (sensibilidad a orden/redacción) con datos sintéticos."""
import asyncio
import random
import re

import pytest

from app.core import decide as D
from app.eval import calibration as C
from app.eval import sensitivity as S

SI = lambda b, m: True   # noqa: E731
LABELS = D.etiquetas(5)


def muestras(n_cal, n_test, escala, seed=1):
    rng = random.Random(seed)
    out = []
    for i in range(n_cal + n_test):
        verdad = rng.choice(LABELS)
        base = {lab: rng.gauss(0, 1) for lab in LABELS}
        base[verdad] += 1.0
        out.append(C.Muestra({k: v * escala for k, v in base.items()}, verdad, "calibracion" if i < n_cal else "test"))
    return out


def test_sobreconfiado_sube_la_temperatura_y_mejora_nll_en_test():
    rec = C.evaluar(muestras(400, 400, 4.0), LABELS, model="m", quant="q4")
    assert rec["aceptada"] and rec["marca"] == "calibrada" and rec["temperatura"] > 2.0
    assert rec["nll_test_despues"] < rec["nll_test_antes"]
    assert rec["ece_test_despues"] < rec["ece_test_antes"] and "ece_empeora" in rec          # el ECE se informa
    assert 0 < rec["exactitud_test"] < 1


def test_infraconfiado_baja_la_temperatura():
    assert C.evaluar(muestras(400, 400, 0.4), LABELS, model="m", quant="q4")["temperatura"] < 0.8


def test_ajuste_es_el_minimo_de_la_nll():
    ms = [m for m in muestras(300, 0, 3.0)]
    t = C.ajustar_temperatura(ms, LABELS)
    assert C.nll(ms, LABELS, t) <= min(C.nll(ms, LABELS, x) for x in (t * 0.8, t * 1.25, 1.0)) + 1e-9
    assert C.ajustar_temperatura(ms, LABELS) == t                                       # determinista


def test_muestra_insuficiente_o_sin_test_no_se_acepta():
    assert not C.evaluar(muestras(10, 10, 4.0), LABELS, model="m", quant="q")["aceptada"]
    r = C.evaluar(muestras(300, 0, 4.0), LABELS, model="m", quant="q")
    assert not r["aceptada"] and r["marca"] == "sin calibrar" and r["temperatura"] == 1.0


def test_muestras_con_etiquetas_incompletas_se_descartan():
    ms = muestras(60, 40, 3.0)
    ms.append(C.Muestra({"A": -1.0}, "A", "test"))
    assert C.evaluar(ms, LABELS, model="m", quant="q")["descartadas"] == 1


def test_store_hash_invalida_y_revocacion(tmp_path):
    st = C.CalibrationStore(tmp_path / "cal.json")
    rec = C.evaluar(muestras(200, 100, 4.0), LABELS, model="m", quant="q4")
    st.guardar(rec)
    p = st.parametros("m", "q4", 4)
    assert p["temperatura"] == rec["temperatura"] and p["hash_temperatura"] == rec["hash"]
    assert st.parametros("m", "q8", 4) == {}                    # cuantización distinta
    assert st.parametros("otro", "q4", 4) == {}                 # modelo distinto
    assert st.parametros("m", "q4", 5) == {}                    # etiquetas distintas
    no_ok = dict(rec, hash=D.hash_calibracion("z", "q", LABELS), aceptada=False)
    st.guardar(no_ok)
    assert st.parametros("z", "q", 4) == {}                     # no aceptada = sin temperatura
    assert len(st.listar()) == 2 and "etiquetas" not in st.listar()[0]
    assert st.revocar(rec["hash"]) and st.parametros("m", "q4", 4) == {} and not st.revocar("nope")
    assert C.CalibrationStore(tmp_path / "no.json").listar() == []


def test_decide_usa_la_calibracion_guardada_sin_cambiar_la_opcion(tmp_path):
    st = C.CalibrationStore(tmp_path / "c.json")
    st.guardar(C.evaluar(muestras(200, 100, 4.0), LABELS, model="m", quant="q4", pregunta="q"))

    async def gen(prompt, **k):
        return {"top_logprobs": {"A": -0.3, "B": -1.0, "C": -2.0, "D": -3.0, "E": -4.0}}
    sin = asyncio.run(D.decide("e", "q", ["x", "y", "z", "w"], "bajo", generate=gen, caps=SI, model="m", quant="q8"))
    con = asyncio.run(D.decide("e", "q", ["x", "y", "z", "w"], "bajo", generate=gen, caps=SI, model="m", quant="q4",
                               **st.parametros("m", "q4", 4, "q")))
    assert con["calibrada"] and not sin["calibrada"] and con["opcion"] == sin["opcion"] == "x"


# ── DC-05 ────────────────────────────────────────────────────────────────────────────────────────────
def proveedor(palabra=None, sesgo=0.0):
    async def gen(prompt, **k):
        filas = re.findall(r"^(\w+)\) (.*)$", prompt, re.M)
        return {"top_logprobs": {lab: (-0.2 if palabra and palabra in txt else -3.0) + (sesgo if i == 0 else 0.0)
                                 for i, (lab, txt) in enumerate(filas)}}

    async def fn(estado, pregunta, opciones, riesgo):
        return await D.decide(estado, pregunta, opciones, riesgo, generate=gen, caps=SI, model="m")
    return fn


CASOS = [{"estado": f"e{i}", "pregunta": "¿cuál?", "opciones": ["archivar", "borrar", "mantener", "mover"], "esperada": "archivar"} for i in range(6)]


def test_ordenes_deterministas_distintos_e_incluyen_identidad_e_inverso():
    o = S.ordenes(list("abcd"), 6, seed=3)
    assert o[0] == list("abcd") and o[1] == list("dcba") and len({tuple(x) for x in o}) == len(o) == 6
    assert o == S.ordenes(list("abcd"), 6, seed=3)
    assert len(S.ordenes(["a", "b"], 10)) == 2


def test_decision_robusta_es_automatizable(tmp_path):
    inf = asyncio.run(S.evaluar_sensibilidad("goal.evaluador", CASOS, proveedor("archivar"), n_ordenes=6))
    assert inf["discrepancia_max"] == 0 and inf["automatizable"] and inf["casos"][0]["modal_correcta"]
    st = S.SensitivityStore(tmp_path / "s.json")
    st.guardar(inf)
    assert S.puede_automatizar("goal.evaluador", st) is True
    assert "sí" in S.informe_markdown([inf])


def test_sesgo_de_posicion_supera_el_margen_y_no_se_automatiza(tmp_path):
    inf = asyncio.run(S.evaluar_sensibilidad("workflow.verificador", CASOS, proveedor("archivar", sesgo=5.0), n_ordenes=6))
    assert inf["discrepancia_max"] > S.MARGEN_DEFECTO and not inf["automatizable"]
    assert inf["casos"][0]["sesgo_primera_opcion"] > 0.5 and any("margen" in m for m in inf["motivos"])
    st = S.SensitivityStore(tmp_path / "s.json")
    st.guardar(inf)
    assert S.puede_automatizar("workflow.verificador", st) is False


def test_sin_medir_o_permisos_nunca_se_automatiza(tmp_path):
    st = S.SensitivityStore(tmp_path / "vacio.json")
    assert S.puede_automatizar("goal.evaluador", st) is False
    st.guardar({"decision_id": "permisos.agente", "automatizable": True})
    assert S.puede_automatizar("permisos.agente", st) is False


def test_pocos_casos_y_demasiadas_opciones():
    inf = asyncio.run(S.evaluar_sensibilidad("x", CASOS[:2], proveedor("archivar")))
    assert not inf["automatizable"] and any("pocos casos" in m for m in inf["motivos"])

    async def falso(estado, pregunta, opciones, riesgo):
        return {"opcion": opciones[0], "probabilidades": {}}
    grande = [{"estado": "", "pregunta": "q", "opciones": [f"o{i}" for i in range(25)]}] * 5
    inf2 = asyncio.run(S.evaluar_sensibilidad("y", grande, falso, n_ordenes=3))
    assert inf2["exige_jerarquia"] and not inf2["automatizable"]


def test_decide_rechaza_cambio_de_redaccion_con_proveedor_sensible():
    """La redacción también se mide: un proveedor que reacciona a la pregunta aparece como discrepancia."""
    async def fn(estado, pregunta, opciones, riesgo):
        return {"opcion": "borrar" if "urgente" in pregunta else "archivar", "probabilidades": {}}
    r = asyncio.run(S.evaluar_caso({"estado": "", "pregunta": "q", "opciones": ["archivar", "borrar"]}, fn, redacciones=["q urgente"], n_ordenes=2))
    assert r["discrepancia"] == 0.5
