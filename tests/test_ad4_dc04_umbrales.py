"""Adenda 4 · DC-04 — umbrales con garantía (Clopper-Pearson + Bonferroni), AUROC/AURC/cobertura. Datos sintéticos con semilla, sin red."""
import itertools
import json
import random

import pytest

from app.core import confidence
from app.core import decision_guarantees as g
from app.eval import thresholds


# ── matemática ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("k,n", [(1, 5), (7, 10), (45, 50), (90, 100), (3, 200), (199, 200)])
def test_cp_inferior_cumple_su_definicion_binomial(k, n):
    a = 0.01
    low = g.clopper_pearson_inferior(k, n, a)
    assert g.binomial_cola_superior(k, n, low) == pytest.approx(a, rel=1e-6)          # P(X>=k | pL) = alpha


@pytest.mark.parametrize("k,n", [(0, 5), (3, 10), (45, 50), (10, 100), (199, 200)])
def test_cp_superior_cumple_su_definicion_binomial(k, n):
    a = 0.01
    up = g.clopper_pearson_superior(k, n, a)
    assert 1.0 - g.binomial_cola_superior(k + 1, n, up) == pytest.approx(a, rel=1e-6)  # P(X<=k | pU) = alpha


def test_cp_extremos_forma_cerrada():
    assert g.clopper_pearson_inferior(66, 66, 0.001) == pytest.approx(0.001 ** (1 / 66), rel=1e-9)
    assert g.clopper_pearson_inferior(0, 10, 0.05) == 0.0
    assert g.clopper_pearson_superior(0, 59, 0.05) == pytest.approx(1 - 0.05 ** (1 / 59), rel=1e-9)
    assert g.clopper_pearson_superior(10, 10, 0.05) == 1.0
    assert g.clopper_pearson_inferior(0, 0, 0.05) == 0.0


def test_auroc_casos_y_fuerza_bruta():
    assert g.auroc([(0.9, True), (0.8, True), (0.2, False), (0.1, False)]) == 1.0
    assert g.auroc([(0.9, False), (0.8, False), (0.2, True), (0.1, True)]) == 0.0
    assert g.auroc([(0.5, True), (0.5, False)]) == 0.5
    assert g.auroc([(0.5, True), (0.4, True)]) is None
    rng = random.Random(3)
    m = [(round(rng.random(), 1), rng.random() < 0.6) for _ in range(120)]           # con empates
    pos = [c for c, ok in m if ok]
    neg = [c for c, ok in m if not ok]
    bruto = sum((1.0 if p > q else 0.5 if p == q else 0.0) for p, q in itertools.product(pos, neg)) / (len(pos) * len(neg))
    assert g.auroc(m) == pytest.approx(bruto, abs=1e-12)


def test_aurc_perfecto_aleatorio_y_empates():
    perfecto = [(1.0 - i / 100, i < 80) for i in range(100)]          # los 80 mejores acertados, los 20 peores fallan
    assert g.aurc(perfecto) < 0.10
    assert g.aurc([(0.7, ok) for ok in [True] * 70 + [False] * 30]) == pytest.approx(0.30)   # sin ranking = riesgo global
    peor = [(i / 100, i < 80) for i in range(100)]                   # invertido
    assert g.aurc(peor) > g.aurc(perfecto)
    assert g.aurc([]) is None


# ── garantía ────────────────────────────────────────────────────────────────
def _muestras_calibradas(rng, n):
    """Confianza ~U(0.5,1) y acierto ~Bernoulli(confianza): precisión real de «conf >= t» = (t+1)/2."""
    out = []
    for _ in range(n):
        c = 0.5 + 0.5 * rng.random()
        out.append((c, rng.random() < c))
    return out


def test_la_garantia_se_cumple_con_la_frecuencia_declarada_y_el_umbral_punto_falla():
    objetivo, alpha = 0.85, 0.05
    rng = random.Random(20261207)
    viol_g = viol_p = auto = 0
    ensayos = 100
    for _ in range(ensayos):
        cal = _muestras_calibradas(rng, 1500)
        r = g.certificar_umbral(cal, objetivo=objetivo, alpha=alpha)
        if r.automatizar:
            auto += 1
            if (r.umbral + 1) / 2 < objetivo:                         # precisión REAL del umbral elegido
                viol_g += 1
        # umbral «punto»: el más bajo cuyo acierto empírico ya llega al objetivo (sin cota)
        for t in sorted({c for c, _ in cal}):
            sel = [ok for c, ok in cal if c >= t]
            if len(sel) >= 50 and sum(sel) / len(sel) >= objetivo:
                if (t + 1) / 2 < objetivo:
                    viol_p += 1
                break
    assert auto >= 0.6 * ensayos                                       # la prueba no es vacía: sí se automatiza
    assert viol_g / ensayos <= alpha                                   # frecuencia garantizada
    assert viol_p / ensayos > viol_g / ensayos + 0.15                  # el punto falla de verdad (por eso no se usa)


def test_aceptacion_acierto_automatizado_en_prueba_alcanza_el_objetivo():
    rng = random.Random(11)
    cal, prueba = _muestras_calibradas(rng, 3000), _muestras_calibradas(rng, 20000)
    r = g.certificar_umbral(cal, objetivo=0.85)
    assert r.automatizar and r.marca == g.MARCA_CALIBRADA and r.cota_inferior >= 0.85
    ev = g.evaluar_en_prueba(r, prueba)
    assert ev["cumple_objetivo"] and ev["acierto"] >= 0.85 and 0 < ev["cobertura"] < 1


def test_calibracion_insuficiente_no_automatiza_nada():
    assert g.certificar_umbral([(0.99, True)] * 40, objetivo=0.9).razon == "calibracion_insuficiente"    # < min_calibracion
    pocas = [(0.90 + i / 1000, True) for i in range(60)]                               # 60 confianzas distintas -> 50 candidatos
    r = g.certificar_umbral(pocas, objetivo=0.9, min_calibracion=10)                   # n alcanza el mínimo pero no la cota con Bonferroni
    assert not r.automatizar and r.umbral is None and r.razon == "ningun_umbral_califica" 
    assert g.certificar_umbral([], objetivo=0.9).automatizar is False
    # con suficientes aciertos sí certifica (0.001**(1/200) = 0.966)
    assert g.certificar_umbral([(0.99, True)] * 200, objetivo=0.9).automatizar is True


def test_bonferroni_max_50_candidatos_y_rejilla_independiente_de_las_etiquetas():
    rng = random.Random(5)
    confs = [rng.random() for _ in range(1000)]
    a = g.certificar_umbral([(c, rng.random() < c) for c in confs], max_candidatos=500)
    b = g.certificar_umbral([(c, rng.random() < 0.3) for c in confs], max_candidatos=500)
    assert a.n_candidatos == b.n_candidatos <= 50
    assert a.alpha_ajustado == pytest.approx(0.05 / a.n_candidatos)
    assert [c.umbral for c in a.candidatos] == [c.umbral for c in b.candidatos]         # solo depende de las confianzas
    pocos = g.certificar_umbral([(0.6, True)] * 30 + [(0.9, True)] * 30)
    assert pocos.n_candidatos == 2 and pocos.alpha_ajustado == pytest.approx(0.025)


def test_invariante_al_orden_de_las_muestras():
    rng = random.Random(8)
    m = _muestras_calibradas(rng, 800)
    r1 = g.certificar_umbral(m, objetivo=0.8)
    rng.shuffle(m)
    assert g.certificar_umbral(m, objetivo=0.8).as_dict() == r1.as_dict()


def test_ece_bajo_no_basta_auroc_cercano_a_azar_y_ningun_umbral():
    """Caso de la evidencia: confianza bien calibrada en promedio pero sin ranking -> ECE bajo, AUROC ~0,5, nada certifica."""
    rng = random.Random(21)
    m = [(0.65 + 0.10 * rng.random(), rng.random() < 0.70) for _ in range(3000)]
    r = g.certificar_umbral(m, objetivo=0.9)
    assert r.ece < 0.05 and 0.45 < r.auroc < 0.56
    assert not r.automatizar and r.razon == "ningun_umbral_califica" and r.cobertura_certificada == 0.0
    assert r.aurc == pytest.approx(r.riesgo_global, abs=0.03)                         # sin ranking, AURC ~ riesgo global


def test_informe_trae_auroc_aurc_ece_y_cobertura():
    rng = random.Random(2)
    r = g.certificar_umbral(_muestras_calibradas(rng, 3000), objetivo=0.85).as_dict()
    for campo in ("auroc", "aurc", "ece", "cobertura_certificada", "cota_inferior", "alpha_ajustado", "marca"):
        assert r[campo] is not None
    assert 0.0 < r["cobertura_certificada"] < 1.0 and r["auroc"] > 0.6


# ── señales, marca y contrato con D1 ────────────────────────────────────────
@pytest.mark.parametrize("senal", ["autoconsistencia", "self_consistency", "verbalizada", "confianza_verbalizada", "VERBALIZED"])
def test_senales_prohibidas_no_automatizan(senal):
    r = g.certificar_umbral([(0.99, True)] * 300, senal=senal)
    assert not r.automatizar and r.razon == "senal_prohibida"


def test_senal_desconocida_y_heuristica_de_texto_no_admitidas():
    assert g.certificar_umbral([(0.99, True)] * 300, senal="heuristica_texto").razon == "senal_no_admitida"
    assert confidence.decidir_con_garantia is not None


def test_sin_calibrar_no_automatiza_y_lleva_marca():
    r = g.certificar_umbral([(0.99, True)] * 300, calibrada=False)
    assert not r.automatizar and r.razon == "sin_calibrar" and r.marca == g.MARCA_SIN_CALIBRAR


def _res_ok():
    return g.certificar_umbral([(0.99, True)] * 300 + [(0.5, False)] * 100, objetivo=0.9)


def test_decidir_contrato_d1():
    res = _res_ok()
    assert res.automatizar
    d = {"opcion": "a", "probabilidades": {"a": 0.99, "ninguna": 0.01}, "calibrada": True}
    assert g.decidir(d, res)["automatizar"] is True and g.decidir(d, res)["marca"] == "calibrada"
    assert g.decidir({**d, "calibrada": False}, res)["automatizar"] is False
    assert g.decidir({**d, "calibrada": False}, res)["marca"] == "sin calibrar"
    assert g.decidir({"opcion": "a", "probabilidades": {"a": 0.4}, "calibrada": True}, res)["razon"] == "bajo_umbral"
    assert g.decidir({"opcion": "ninguna", "probabilidades": {"ninguna": 0.99}, "calibrada": True}, res)["razon"] == "opcion_ninguna"
    assert g.decidir(d, None)["automatizar"] is False
    assert g.decidir(d, g.certificar_umbral([(0.9, True)] * 5))["automatizar"] is False
    assert g.decidir({"opcion": "z", "probabilidades": {"a": 1.0}, "calibrada": True}, res)["automatizar"] is False
    assert g.decidir({}, res)["automatizar"] is False


def test_muestras_desde_decisiones():
    ds = [{"opcion": "a", "probabilidades": {"a": 0.8, "b": 0.2}, "calibrada": True},
          {"opcion": "b", "probabilidades": {"a": 0.3, "b": 0.7}, "calibrada": False}]
    m, todas = g.muestras_desde_decisiones(ds, ["a", "a"])
    assert m == [(0.8, True), (0.7, False)] and todas is False
    with pytest.raises(ValueError):
        g.muestras_desde_decisiones(ds, ["a"])
    with pytest.raises(ValueError):
        g.certificar_umbral([(1.5, True)])


# ── integración detrás de interruptor + registro ────────────────────────────
def test_interruptor_apagado_por_defecto_y_reversion(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_DECISION_GUARANTEES", raising=False)
    d = {"opcion": "a", "probabilidades": {"a": 0.99}, "calibrada": True}
    assert confidence.garantias_activas() is False and confidence.decidir_con_garantia(d, _res_ok()) is None
    assert confidence.should_escalate(0.3, 0, 2) is True                           # comportamiento anterior intacto
    monkeypatch.setenv("ANDROMEDA_DECISION_GUARANTEES", "1")
    assert confidence.decidir_con_garantia(d, _res_ok())["accion"] == "automatizar"
    assert confidence.decidir_con_garantia(d, None)["accion"] == "preguntar"
    assert confidence.decidir_con_garantia(d, _res_ok(), senal="verbalizada")["accion"] == "preguntar"
    assert isinstance(confidence.d1_disponible(), bool)
    monkeypatch.setenv("ANDROMEDA_DECISION_GUARANTEES", "0")
    assert confidence.decidir_con_garantia(d, _res_ok()) is None


def test_registro_invalida_por_hash_y_roundtrip(tmp_path):
    reg = thresholds.RegistroUmbrales()
    reg.registrar("intencion", "h1", _res_ok())
    assert reg.obtener("intencion", "h1").automatizar is True
    assert reg.obtener("intencion", "h2") is None                                   # cambió modelo/prompt -> sin umbral
    assert reg.obtener("otra", "h1") is None
    f = tmp_path / "t.json"
    reg.guardar(f)
    r2 = thresholds.RegistroUmbrales.cargar(f)
    assert r2.obtener("intencion", "h1").as_dict() == _res_ok().as_dict()
    f.write_text("{corrupto", encoding="utf-8")
    assert thresholds.RegistroUmbrales.cargar(f).resumen() == []                    # corrupto -> nada se automatiza
    assert thresholds.RegistroUmbrales.cargar(tmp_path / "no.json").resumen() == []


def test_informe_y_rutas_de_solo_lectura(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routes import ad4_thresholds
    rng = random.Random(4)
    inf = thresholds.informe(_muestras_calibradas(rng, 3000), _muestras_calibradas(rng, 5000), objetivo=0.85)
    assert inf["prueba"]["cumple_objetivo"] is True
    reg = thresholds.RegistroUmbrales()
    reg.registrar("intencion", "h1", g.certificar_umbral(_muestras_calibradas(rng, 3000), objetivo=0.85))
    f = tmp_path / "t.json"
    reg.guardar(f)
    monkeypatch.setenv("ANDROMEDA_DECISION_THRESHOLDS_FILE", str(f))
    monkeypatch.delenv("ANDROMEDA_DECISION_GUARANTEES", raising=False)
    app = FastAPI()
    app.include_router(ad4_thresholds.router)
    c = TestClient(app)
    j = c.get("/api/decision-thresholds").json()
    assert j["activo"] is False and j["umbrales"][0]["tipo"] == "intencion" and j["umbrales"][0]["marca"] == "calibrada"
    assert c.get("/api/decision-thresholds/intencion").json()["hash_decision"] == "h1"
    assert c.get("/api/decision-thresholds/nada").status_code == 404
    assert c.post("/api/decision-thresholds", json={}).status_code == 405           # solo lectura
    assert c.put("/api/decision-thresholds/intencion", json={}).status_code == 405
    json.dumps(c.get("/api/decision-thresholds/intencion").json())
