"""Hallazgos G1, G4 y G6 del diagnóstico del 05/11 (Andromeda Lite 1.2)."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


# ── G1: el ADR usa un solo LLM y no tiene modelo fijo ───────────────────────
from app.routes import adr


def _req(body, activos, instalado=lambda m: m):
    reg = SimpleNamespace(get_active=lambda: activos, _pick_available=instalado)
    state = SimpleNamespace(settings=SimpleNamespace(ollama_base_url="http://x:11434"), registry=reg)

    async def _json():
        return body
    return SimpleNamespace(json=_json, app=SimpleNamespace(state=state))


def test_g1_el_codigo_no_tiene_el_modelo_fijo():
    assert "mistral:7b" not in (ROOT / "backend/app/routes/adr.py").read_text(encoding="utf-8")


def test_g1_descarga_el_otro_llm_antes_de_generar(monkeypatch):
    orden = []
    from app.inference import single_model

    async def ensure(base, model, **kw):
        orden.append(("ensure", model))
        return []

    async def generar(base, model, mensajes):
        orden.append(("generar", model))
        return "# ADR"
    monkeypatch.setattr(single_model, "ensure", ensure)
    monkeypatch.setattr(adr, "_generar_en_streaming", generar)
    esp = SimpleNamespace(id="generalist", model_name="gemma3:27b")
    r = asyncio.run(adr.generate_adr(_req({"decision": "Usar FastAPI"}, [esp])))
    assert r.status_code == 200
    assert orden == [("ensure", "gemma3:27b"), ("generar", "gemma3:27b")]


def test_g1_usa_el_modelo_instalado_igual_que_el_chat(monkeypatch):
    from app.inference import single_model
    usados = []

    async def ensure(base, model, **kw):
        usados.append(model)
        return []

    async def generar(base, model, mensajes):
        return "# ADR"
    monkeypatch.setattr(single_model, "ensure", ensure)
    monkeypatch.setattr(adr, "_generar_en_streaming", generar)
    esp = SimpleNamespace(id="generalist", model_name="gemma3:27b")
    asyncio.run(adr.generate_adr(_req({"decision": "x"}, [esp], instalado=lambda m: "gemma3:4b")))
    assert usados == ["gemma3:4b"]


def test_g1_sin_modelo_error_claro_y_sin_inventar_uno():
    r = asyncio.run(adr.generate_adr(_req({"decision": "x"}, [])))
    assert r.status_code == 409
    assert json.loads(r.body)["error_key"] == "err.no_model_available"


# ── G4: esperar a Ollama sin errores y sin arrancarlo ───────────────────────
from app import ollama_resolver as res


def _sin_ollama_hasta(n_intentos, url="http://127.0.0.1:11434"):
    estado = {"n": 0}

    async def fake(preferred=None):
        estado["n"] += 1
        return (url, ["gemma3:4b"]) if estado["n"] > n_intentos else (None, [])
    return fake, estado


def test_g4_espera_creciente_y_lo_encuentra(monkeypatch, caplog):
    fake, estado = _sin_ollama_hasta(4)
    monkeypatch.setattr(res, "resolve_with_models", fake)
    esperas = []

    async def dormir(s):
        esperas.append(s)
        assert res.is_waiting() is True               # durante la espera el estado es visible
    with caplog.at_level(logging.DEBUG):
        url, modelos = asyncio.run(res.wait_for_ollama(None, sleep=dormir))
    assert url == "http://127.0.0.1:11434" and modelos == ["gemma3:4b"]
    assert esperas == sorted(esperas) and len(esperas) == 4 and esperas[0] < esperas[-1]
    assert max(esperas) <= res.ESPERA_TOPE_S
    assert res.is_waiting() is False
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]        # sin errores en el registro


def test_g4_si_nunca_aparece_se_rinde_a_los_60_s(monkeypatch):
    fake, _ = _sin_ollama_hasta(10 ** 9)
    monkeypatch.setattr(res, "resolve_with_models", fake)
    esperas = []

    async def dormir(s):
        esperas.append(s)
    url, modelos = asyncio.run(res.wait_for_ollama(None, sleep=dormir))
    assert url is None and modelos == []
    assert 45 <= sum(esperas) <= res.ESPERA_MAX_S
    assert res.is_waiting() is False


def test_g4_nunca_arranca_ollama():
    src = (ROOT / "backend/app/ollama_resolver.py").read_text(encoding="utf-8")
    cuerpo = src[src.index("async def wait_for_ollama"):]
    assert "subprocess" not in cuerpo and "Popen" not in cuerpo and "ollama serve" not in cuerpo


def test_g4_mientras_espera_los_fallos_a_ollama_no_son_error(monkeypatch):
    from app.observability.tracing import nivel_red
    assert nivel_red("http://127.0.0.1:11434/api/ps", "/api/ps", esperado=True) == "error"        # fuera de la espera
    monkeypatch.setattr(res, "_waiting", True)
    assert nivel_red("http://127.0.0.1:11434/api/ps", "/api/ps", esperado=True) == "info"
    assert nivel_red("", "/api/health", esperado=False) == "info"
    assert nivel_red("https://example.com/x", "/x", esperado=True) == "error"                     # otros fallos siguen siéndolo


def test_g4_el_arranque_ya_no_avisa_con_warning_sino_que_espera():
    src = (ROOT / "backend/app/__init__.py").read_text(encoding="utf-8") + (ROOT / "backend/app/core/ollama_boot.py").read_text(encoding="utf-8")   # 4-dic: sondeo extraído
    assert "no encontrado (probadas varias URLs)" not in src
    assert "wait_for_ollama" in src and "esperar-ollama" in src


# ── G6: el evento final dice qué modelo respondió ───────────────────────────
def test_g6_el_evento_final_incluye_model_used():
    src = (ROOT / "backend/app/routes/chat.py").read_text(encoding="utf-8")
    assert 'meta["model_used"]' in src


def test_g6_el_autotest_lee_model_used_y_falla_si_no_llega():
    pasos = (ROOT / "backend/app/diagnostics/selftest_steps.py").read_text(encoding="utf-8")
    assert 'm.get("model_used")' in pasos
    flujo = (ROOT / "backend/app/diagnostics/selftest_flow.py").read_text(encoding="utf-8")
    assert 'if st == OK and not r["models"]:\n                st = FAIL' in flujo


# ── G7: el vigilante señala QUIÉN bloquea el bucle ───────────────────────────
import time


def _bloqueo_de_prueba():
    time.sleep(0.8)                      # bloquea el bucle a propósito


def test_g7_el_vigilante_registra_la_pila_de_quien_bloquea():
    from app.observability import diagnostics as diag, tracing

    async def main():
        tracing.start_loop_watchdog()
        await asyncio.sleep(0.3)         # varios latidos normales: no debe avisar
        antes = len([e for e in diag.get_events(category="rendimiento") if "bloqueado >" in e["event"]])
        assert antes == 0
        _bloqueo_de_prueba()
        await asyncio.sleep(0.3)

    tracing.stop_loop_watchdog()                                      # el que haya dejado otra prueba con su bucle sin cerrar: impediría arrancar este
    diag.clear()
    try:
        asyncio.run(main())
    finally:
        tracing.stop_loop_watchdog()
    evs = [e for e in diag.get_events(category="rendimiento") if "bloqueado >" in e["event"]]
    assert len(evs) == 1                                              # un aviso por bloqueo, no uno por latido
    assert "_bloqueo_de_prueba" in evs[0]["detail"]                   # la pila nombra la función que bloqueaba


def test_g7_sin_bloqueos_no_hay_avisos():
    from app.observability import diagnostics as diag, tracing

    async def main():
        tracing.start_loop_watchdog()
        for _ in range(8):
            await asyncio.sleep(0.1)
    diag.clear()
    try:
        asyncio.run(main())
    finally:
        tracing.stop_loop_watchdog()
    assert not [e for e in diag.get_events(category="rendimiento") if "bloqueado >" in e["event"]]
