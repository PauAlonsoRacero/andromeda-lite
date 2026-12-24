"""DC-02: primitiva decide() con proveedor falso (logprobs sintéticos, sin red ni modelo)."""
import asyncio
import re

import pytest

from app.core import decide as D


def run(c):
    return asyncio.run(c)


def fake(palabra="", sesgo_primera=0.0, extra=None, sin=(), espacio=False):
    """Proveedor falso: favorece la opción cuyo texto contiene `palabra`; `sesgo_primera` suma a la primera etiqueta."""
    llamadas = []

    async def generate(prompt, *, max_tokens, top_logprobs, seed, temperature):
        llamadas.append({"max_tokens": max_tokens, "top_logprobs": top_logprobs, "seed": seed, "temperature": temperature})
        filas = re.findall(r"^(\w+)\) (.*)$", prompt, re.M)
        top = {}
        for i, (lab, txt) in enumerate(filas):
            lp = -0.2 if palabra and palabra in txt else -3.0
            if i == 0:
                lp += sesgo_primera
            if lab not in sin:
                top[(" " + lab) if espacio else lab] = lp
        top.update(extra or {})
        return {"top_logprobs": top}
    generate.llamadas = llamadas
    return generate


SI = lambda b, m: True   # noqa: E731
NO = lambda b, m: False  # noqa: E731
OPS = ["borrar", "archivar", "mantener"]


def dec(**kw):
    base = dict(estado="e", pregunta="¿qué hago?", opciones=OPS, riesgo="medio", caps=SI, model="m", quant="q4")
    base.update(kw)
    return run(D.decide(base.pop("estado"), base.pop("pregunta"), base.pop("opciones"), base.pop("riesgo"), **base))


def test_etiquetas_letras_y_ceros():
    assert D.etiquetas(3) == ["A", "B", "C"]
    assert D.etiquetas(26)[-1] == "Z"
    e = D.etiquetas(30)
    assert e[0] == "01" and e[-1] == "30" and len({len(x) for x in e}) == 1
    assert D.etiquetas(100 - 1)[0] == "01"
    with pytest.raises(D.OpcionesInvalidas):
        D.etiquetas(100)


def test_una_generacion_de_un_token_y_siempre_ninguna():
    g = fake("archivar")
    r = dec(generate=g)
    assert len(g.llamadas) == 1 and g.llamadas[0]["max_tokens"] == 1 and g.llamadas[0]["top_logprobs"] >= 4
    assert r["opcion"] == "archivar"
    assert list(r["etiquetas"].values())[-1] == D.NINGUNA and D.NINGUNA in r["probabilidades"]


def test_renormaliza_solo_sobre_etiquetas_permitidas():
    r = dec(generate=fake("archivar", extra={"Z": -0.01, "hola": -0.0001}))
    assert abs(sum(r["probabilidades"].values()) - 1) < 1e-4
    assert set(r["probabilidades"]) == set(OPS) | {D.NINGUNA}      # «Z» y «hola» no cuentan


def test_tokens_con_espacio_inicial():
    assert dec(generate=fake("mantener", espacio=True))["opcion"] == "mantener"


def test_sin_calibrar_si_falta_una_etiqueta():
    r = dec(generate=fake("archivar", sin=("C",)), temperatura=2.0, hash_temperatura="x")
    assert r["calibrada"] is False and "faltan" in r["motivo_sin_calibrar"] and r["opcion"] == "archivar"


def test_sin_soporte_de_logprobs_usa_estructurada():
    g = fake("archivar")

    async def estructurada(prompt, labels, seed=0):
        return "C"
    r = dec(generate=g, structured=estructurada, caps=NO)
    assert g.llamadas == [] and r["fuente"] == "estructurada" and r["opcion"] == "mantener"
    assert r["probabilidades"] == {} and r["calibrada"] is False


def test_sin_nada_devuelve_ninguna():
    r = dec()
    assert r["opcion"] == D.NINGUNA and r["calibrada"] is False and r["concede_permisos"] is False


def test_backend_caps_ausente_es_sin_calibrar(monkeypatch):
    import builtins
    real = builtins.__import__

    def imp(name, *a, **k):
        if name.endswith("backend_caps"):
            raise ImportError(name)
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", imp)
    assert D._caps_por_defecto("ollama", "m") is False


def test_calibrada_solo_con_hash_coincidente_y_la_opcion_no_cambia():
    labels = D.etiquetas(4)
    h = D.hash_calibracion("m", "q4", labels, "¿qué hago?")          # cierre 9-dic: el hash incluye la pregunta de la decisión
    g = fake("archivar", sesgo_primera=1.5)
    base = dec(generate=g)
    cal = dec(generate=g, temperatura=3.0, hash_temperatura=h)
    assert base["calibrada"] is False and cal["calibrada"] is True and cal["temperatura"] == 3.0
    assert cal["opcion"] == base["opcion"]
    assert cal["probabilidades"] != base["probabilidades"]
    for t in (0.05, 0.5, 1, 7, 20):
        assert dec(generate=g, temperatura=t, hash_temperatura=h)["opcion"] == base["opcion"]
    for otro in (D.hash_calibracion("m", "q8", labels, "¿qué hago?"), D.hash_calibracion("m2", "q4", labels, "¿qué hago?"),
                 D.hash_calibracion("m", "q4", D.etiquetas(5), "¿qué hago?"), D.hash_calibracion("m", "q4", labels, "otra pregunta")):
        r = dec(generate=g, temperatura=3.0, hash_temperatura=otro)
        assert r["calibrada"] is False and r["temperatura"] == 1.0 and "hash" in r["motivo_sin_calibrar"]


def test_hash_cambia_con_el_prompt(monkeypatch):
    labels = D.etiquetas(4)
    h = D.hash_calibracion("m", "q4", labels)
    monkeypatch.setattr(D, "PLANTILLA", D.PLANTILLA + " (v2)")
    assert D.hash_calibracion("m", "q4", labels) != h


def test_determinista_con_la_misma_semilla():
    a = dec(generate=fake("borrar"), seed=7)
    b = dec(generate=fake("borrar"), seed=7)
    assert a == b


def test_desempate_por_orden_de_etiqueta():
    async def g(prompt, **k):
        return {"top_logprobs": {"A": -1.0, "B": -1.0, "C": -1.0, "D": -1.0}}
    assert dec(generate=g)["opcion"] == "borrar"


def test_permisos_prohibidos():
    with pytest.raises(D.DecisionProhibida):
        dec(riesgo="permisos", generate=fake())
    with pytest.raises(D.DecisionProhibida):
        dec(decision_id="permisos.agente", generate=fake())
    with pytest.raises(D.DecisionProhibida):
        dec(decision_id="seguridad.guardian_reglas", generate=fake())
    assert dec(decision_id="goal.evaluador", generate=fake("borrar"))["opcion"] == "borrar"


def test_mas_de_20_opciones_pide_jerarquia():
    ops = [f"op{i}" for i in range(25)]
    with pytest.raises(D.OpcionesInvalidas):
        dec(opciones=ops, generate=fake())
    grupos = {f"g{j}": [f"op{j}_{i}" for i in range(5)] for j in range(5)}

    async def g(prompt, **k):
        filas = re.findall(r"^(\w+)\) (.*)$", prompt, re.M)
        return {"top_logprobs": {lab: (-0.1 if txt in ("g2", "op2_3") else -4.0) for lab, txt in filas}}
    r = run(D.decide_jerarquico("e", "q", grupos, "bajo", generate=g, caps=SI, model="m"))
    assert r["grupo"] == "g2" and r["opcion"] == "op2_3" and r["etapas"] == 2 and r["calibrada"] is False
    assert 0 < r["probabilidades"]["op2_3"] < 1


def test_opciones_invalidas():
    for ops in ([], ["a", "a"], ["", "x"]):
        with pytest.raises(D.OpcionesInvalidas):
            dec(opciones=ops)
