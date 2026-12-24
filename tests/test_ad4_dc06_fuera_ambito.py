"""Adenda 4 · DC-06 — «ninguna/no sé», fuga fuera de ámbito y cascada pequeño->mayor. Banco SINTÉTICO con semilla, sin red ni modelo."""
import pytest

from app.core import capable_model as cm
from app.core import decision_guarantees as g
from app.core import escalation
from app.eval import ood_bank as ob

MARGEN = 0.10


@pytest.fixture(scope="module")
def banco():
    return ob.generar_banco(seed=7)


def _par(items):
    return [(i["conf_pequeno"], i["correcta_pequeno"]) for i in items]


def test_banco_reproducible_particiones_y_procedencia(banco):
    assert ob.generar_banco(seed=7) == banco and ob.generar_banco(seed=8) != banco
    assert banco["procedencia"] == "sintetico"
    assert ob.fuera(banco["calibracion"]) and ob.fuera(banco["prueba"]) and ob.dentro(banco["prueba"])


def test_ninguna_siempre_presente_y_nunca_se_automatiza():
    assert g.con_ninguna(["a", "b"]) == ["a", "b", "ninguna"]
    assert g.con_ninguna(["ninguna", "a", "a"]) == ["a", "ninguna"]
    assert g.con_ninguna([]) == ["ninguna"]
    res = g.certificar_umbral([(0.99, True)] * 300)
    d = {"opcion": "ninguna", "probabilidades": {"ninguna": 0.999}, "calibrada": True}
    assert g.decidir(d, res) ["automatizar"] is False


def test_fuga_sin_control_supera_el_margen_y_con_control_queda_por_debajo(banco):
    cal_d, cal_f = ob.dentro(banco["calibracion"], "facil"), ob.fuera(banco["calibracion"], "facil")
    pru_f = ob.fuera(banco["prueba"], "facil")
    # 1) umbral solo por acierto: certifica, pero deja pasar mucha fuera de ámbito (la evidencia: el modelo da predicción igualmente)
    solo = g.certificar_umbral(_par(cal_d), objetivo=0.85)
    assert solo.automatizar
    fuga_solo = g.fuga_fuera_ambito([ob.como_decision(i) for i in pru_f], solo)
    assert fuga_solo["fuga"] > MARGEN
    # 2) umbral con restricción de fuga: la cota superior en calibración y la fuga medida en PRUEBA quedan bajo el margen
    con = g.certificar_umbral(_par(cal_d), objetivo=0.85, muestras_fuera_ambito=[i["conf_pequeno"] for i in cal_f], margen_fuga=MARGEN)
    assert con.automatizar and con.umbral > solo.umbral
    fuga = g.fuga_fuera_ambito([ob.como_decision(i) for i in pru_f], con)
    assert fuga["fuga"] <= MARGEN and fuga["n"] == len(pru_f)
    assert g.cumple_margen_fuga(g.fuga_fuera_ambito([ob.como_decision(i) for i in cal_f], con), MARGEN)
    assert con.cobertura_certificada < solo.cobertura_certificada                  # el control cuesta cobertura: se informa


def test_margen_imposible_no_automatiza(banco):
    cal_d, cal_f = ob.dentro(banco["calibracion"], "facil"), ob.fuera(banco["calibracion"], "facil")
    r = g.certificar_umbral(_par(cal_d), objetivo=0.85, muestras_fuera_ambito=[i["conf_pequeno"] for i in cal_f], margen_fuga=0.0001)
    assert not r.automatizar and r.razon == "ningun_umbral_califica"


def test_cascada_solo_donde_hay_ahorro_sin_perdida(banco):
    cal = {s: ob.dentro(banco["calibracion"], s) for s in ob.SEGMENTOS}
    pru = {s: ob.dentro(banco["prueba"], s) for s in ob.SEGMENTOS}
    r = g.cascada_por_segmento(cal, pru, objetivo=0.85, coste_pequeno=1.0, coste_mayor=4.0, tolerancia=0.02)
    f, d = r["facil"], r["dificil"]
    assert f["activa"] is True and f["ahorro"] > 0 and f["acierto_cascada"] >= f["acierto_mayor"] - 0.02
    assert f["coste_cascada"] < f["coste_mayor_solo"] and 0 < f["cobertura_pequeno"] < 1
    assert d["activa"] is False and d["razon"] == "umbral_no_certifica" and d["ahorro"] is None   # se reduce al mayor: no se activa


def test_cascada_rechaza_si_pierde_precision_o_no_ahorra(banco):
    res = g.certificar_umbral(_par(ob.dentro(banco["calibracion"], "facil")), objetivo=0.85)
    pru = ob.dentro(banco["prueba"], "facil")
    malo = [{**i, "correcta_mayor": True} for i in pru]                              # mayor perfecto: la cascada pierde precisión
    assert g.evaluar_cascada(malo, res, tolerancia=0.0)["razon"] == "perdida_de_precision"
    caro = g.evaluar_cascada(pru, res, coste_pequeno=5.0, coste_mayor=4.0)           # el pequeño cuesta más que el mayor
    assert caro["razon"] == "sin_ahorro" and caro["activa"] is False
    assert g.evaluar_cascada(pru[:5], res)["razon"] == "prueba_insuficiente"
    assert g.evaluar_cascada(pru, g.certificar_umbral([(0.9, True)] * 5))["razon"] == "umbral_no_certifica"


def test_interruptor_escalation_y_mayor_local(monkeypatch):
    informe = {"facil": {"activa": True}, "dificil": {"activa": False}}
    monkeypatch.delenv("ANDROMEDA_DECISION_GUARANTEES", raising=False)
    assert escalation.cascada_permitida("facil", informe) is False
    monkeypatch.setenv("ANDROMEDA_DECISION_GUARANTEES", "1")
    assert escalation.cascada_permitida("facil", informe) is True
    assert escalation.cascada_permitida("dificil", informe) is False
    assert escalation.cascada_permitida("nuevo", informe) is False and escalation.cascada_permitida("facil", None) is False

    cat = {"p:3b": {"name": "p:3b", "params_b": 3}, "m:9b": {"name": "m:9b", "params_b": 9}, "g:27b": {"name": "g:27b", "params_b": 27},
           "c:1b": {"name": "c:1b", "params_b": 1}}
    kw = dict(datos={}, catalogo=cat, clasificar=lambda m: {}, es_embedding=lambda n: False, es_vision=lambda n: False,
              tools_declaradas=lambda n: True)
    monkeypatch.delenv("ANDROMEDA_DECISION_GUARANTEES", raising=False)
    assert cm.mayor_local("p:3b", ["p:3b", "m:9b"], **kw) is None
    monkeypatch.setenv("ANDROMEDA_DECISION_GUARANTEES", "1")
    assert cm.mayor_local("p:3b", ["p:3b", "m:9b", "g:27b", "c:1b"], **kw)["model"] == "m:9b"     # el menor de los mayores
    assert cm.mayor_local("g:27b", ["g:27b", "c:1b", "p:3b"], **kw) is None                        # no hay mayor instalado
    assert cm.mayor_local("p:3b", ["p:3b", "m:9b-cloud"], **kw) is None                           # nunca cloud
