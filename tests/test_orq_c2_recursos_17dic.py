"""ORQ C2 + bajada por recursos (17-dic, noche).
- C2: un paso mixto («comprueba y corrige») es implementación: no se restringen las herramientas de editar.
- Bajada por recursos: si el modelo pequeño/mediano es MÁS LENTO, se baja igualmente cuando la fase no necesita herramientas (salida)
  o la velocidad no es crítica (penalización dentro de la tolerancia declarada y del tiempo que queda). Si el objetivo no cabe en
  memoria se prueba el siguiente candidato en el mismo punto seguro. Sin medición, con pocas rondas o calidad insuficiente: no se baja."""
import asyncio

import pytest

from app.agent import phase_replay as rp
from app.agent import phase_router as pr

from test_orquestador_fases_17dic import _fake_loop

S = pr.Signals

# El grande es el MÁS RÁPIDO (como flint:40b MoE en el Mac): bajar solo puede justificarse por recursos.
LENTOS = {
    "grande:27b": {"parametros": "27B", "cuantizacion": "Q4_K_M", "coste": {"tools": {"generacion_tok_s": 130.0}},
                   "herramientas": {"native": {"tools": {"p": 1.0}}}},
    "mediano:12b": {"parametros": "12B", "cuantizacion": "Q4_K_M", "coste": {"tools": {"generacion_tok_s": 100.0}},
                    "herramientas": {"native": {"tools": {"p": 0.95}}}},
    "pequeno:4b": {"parametros": "4B", "cuantizacion": "Q4_K_M", "coste": {"tools": {"generacion_tok_s": 90.0}},
                   "herramientas": {"native": {"tools": {"p": 0.92}}}},
}
INST = ["grande:27b", "mediano:12b", "pequeno:4b"]


def _r(profiles=LENTOS, installed=INST, **kw):
    act = []

    async def activate(base, m):
        act.append(m)
        return {}
    r = pr.PhaseRouter(start_model="grande:27b", base="http://127.0.0.1:11434", installed=lambda: installed,
                       make_chat=lambda m: (lambda msgs, opts: None), activate=activate, profiles=profiles, catalog={}, **kw)
    return r, act


def _salida(r, loop):
    asyncio.run(r.at_safe_point(loop, [], 1))
    loop.plan_store.items = [{"text": "Implementar", "status": "done"}, {"text": "Redactar", "status": "done"}]
    asyncio.run(r.at_safe_point(loop, [], 3))


def _route(loop):
    return [e for e in loop.ev if e["type"] == "phase_route" and e.get("action") in ("switch", "skip")]


# ── C2 ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("texto", ["Comprueba y corrige el bug", "Ejecutar los tests y arreglar los fallos", "Run the tests and fix them",
                                   "Valida i corregeix el càlcul"])
def test_paso_mixto_es_implementacion(texto):
    assert pr.classify(S(plan=[{"text": texto, "status": "in_progress"}], rnd=2)) == ("compleja", "paso_mixto")


def test_pasos_puros_no_cambian():
    assert pr.classify(S(plan=[{"text": "Ejecutar las pruebas y medir", "status": "in_progress"}]))[0] == "verificar"
    assert pr.classify(S(plan=[{"text": "Implementar el parser", "status": "in_progress"}]))[0] == "compleja"
    assert pr.classify(S(plan=[{"text": "Redactar el resumen final", "status": "in_progress"}]))[0] == "salida"
    bloq = [{"text": "Ejecutar las pruebas y arreglar", "status": "in_progress"}]       # el bloqueo previo conserva su motivo
    assert pr.classify(S(plan=bloq, blocked_step="Ejecutar las pruebas y arreglar")) == ("compleja", "paso_necesita_editar")


def test_paso_mixto_no_retira_editar_aunque_haya_cambiado_de_modelo():
    plan = [{"text": "Comprueba y corrige el bug", "status": "in_progress"}]
    loop = _fake_loop(plan, model="grande:27b")
    r, _ = _r()
    r._lane = ("verificar", "grande:27b")
    r._enter_phase(loop, "compleja", "verificar", 3)
    assert r.hidden == set() and r.blocked(loop, "write_file") is None


# ── bajada por recursos ────────────────────────────────────────────────────────────────────────────────────────────
def test_salida_sin_herramientas_baja_al_pequeno_aunque_sea_mas_lento():
    loop = _fake_loop([], model="grande:27b")
    r, act = _r()
    _salida(r, loop)
    assert act == ["pequeno:4b"] and loop.model == "pequeno:4b"
    sw = _route(loop)[-1]
    assert sw["action"] == "switch" and sw["estimate"]["recursos"]["motivo"] == "salida_sin_herramientas"
    assert sw["estimate"]["recursos"]["penalizacion_s"] > 0                   # se dice que es más lento
    snap = [p for t, p in loop.logs if t == "state_change" and p.get("state") == "phase_decision"][-1]
    assert rp.replay(snap)["status"] == "OK"


def test_salida_con_poco_tiempo_no_baja():
    import time
    loop = _fake_loop([], model="grande:27b")
    loop.max_seconds, loop._t0 = 30, time.monotonic() - 25                     # quedan ~5 s
    r, act = _r()
    _salida(r, loop)
    assert act == [] and _route(loop)[-1]["why"] == "sin_tiempo"


def test_verificar_lento_dentro_de_tolerancia_baja_y_fuera_no(monkeypatch):
    def run():
        loop = _fake_loop([], model="grande:27b")
        loop.max_rounds = 30
        r, act = _r()
        asyncio.run(r.at_safe_point(loop, [], 1))
        loop.plan_store.items = [{"text": "Ejecutar las pruebas", "status": "in_progress"},
                                 *({"text": f"paso {i}", "status": "pending"} for i in range(6))]
        asyncio.run(r.at_safe_point(loop, [], 2))
        return loop, act
    loop, act = run()
    assert act == ["mediano:12b"] and _route(loop)[-1]["estimate"]["recursos"]["motivo"] == "velocidad_no_critica"
    monkeypatch.setenv("ANDROMEDA_PHASE_SLOW_TOLERANCE", "0")
    loop, act = run()
    assert act == [] and _route(loop)[-1]["why"] == "demasiado_lento"


def test_apagado_vuelve_a_bajar_solo_si_es_mas_rapido(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_PHASE_RESOURCE_DOWN", "0")
    loop = _fake_loop([], model="grande:27b")
    r, act = _r()
    _salida(r, loop)
    assert act == [] and _route(loop)[-1]["why"] == "no_mas_rapido"


def test_sin_medicion_o_calidad_insuficiente_no_baja():
    sin = {k: {**v, "coste": {}} if k != "grande:27b" else v for k, v in LENTOS.items()}
    loop = _fake_loop([], model="grande:27b")
    r, act = _r(profiles=sin)
    _salida(r, loop)
    assert act == []
    flojo = {**LENTOS, "pequeno:4b": {**LENTOS["pequeno:4b"], "herramientas": {"native": {"tools": {"p": 0.5}}}},
             "mediano:12b": {**LENTOS["mediano:12b"], "herramientas": {"native": {"tools": {"p": 0.5}}}}}
    loop = _fake_loop([], model="grande:27b")
    r, act = _r(profiles=flojo)
    _salida(r, loop)
    assert act == []


def test_si_no_cabe_prueba_el_siguiente_candidato():
    async def budget(base, m, dev):
        peso = {"grande:27b": 16.0, "mediano:12b": 40.0, "pequeno:4b": 3.0}[m]
        from types import SimpleNamespace
        return {"peso_gib": peso, "kv": SimpleNamespace(bytes_per_token=1000), "max_ctx": 131072}
    PROF = {**LENTOS, "mediano:12b": {**LENTOS["mediano:12b"], "coste": {"tools": {"generacion_tok_s": 300.0}}},
            "pequeno:4b": {**LENTOS["pequeno:4b"], "coste": {"tools": {"generacion_tok_s": 280.0}}}}
    loop = _fake_loop([], model="grande:27b")
    loop.max_rounds = 30
    r, act = _r(profiles=PROF, budget=budget, available_gib=lambda: 10.0)
    asyncio.run(r.at_safe_point(loop, [], 1))
    loop.plan_store.items = [{"text": "Ejecutar las pruebas", "status": "in_progress"},
                             *({"text": f"paso {i}", "status": "pending"} for i in range(6))]
    asyncio.run(r.at_safe_point(loop, [], 2))
    assert "mediano:12b" in r.vetoed and act == ["pequeno:4b"]               # el mediano no cabe: se usa el pequeño
    snaps = [p for t, p in loop.logs if t == "state_change" and p.get("state") == "phase_decision"]
    assert rp.check_sequence(snaps)["ok"] and all(rp.replay(s)["status"] == "OK" for s in snaps)
