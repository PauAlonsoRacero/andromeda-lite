"""§4.16-3 — ficha de fiabilidad de herramientas por modelo: sondas, valoración, decisión del modo y API."""
import asyncio
import json
import time

import pytest

from app.agent import reliability as R
from app.agent.loop import ModelReply


def run(c):
    return asyncio.run(c)


SOL = {  # lo que haría un modelo perfecto, por sonda
    "string": [("get_weather", {"city": "Madrid"})], "entero": [("set_timer", {"minutes": 10})],
    "enum": [("set_mode", {"mode": "lento"})], "ruta": [("read_file", {"path": "docs/notas.md"})],
    "anidado": [("create_event", {"title": "Dentista", "when": {"date": "2026-03-05", "time": "16:30"}})],
    "lista": [("add_tags", {"tags": ["urgente", "casa"]})], "booleano": [("set_flag", {"enabled": False})],
    "decimal": [("set_price", {"euros": 19.5})], "varias": [("get_weather", {"city": "París"}), ("get_weather", {"city": "Roma"})],
    "elegir": [("search_notes", {"query": "factura", "limit": 3})], "opcional": [("search_notes", {"query": "vacaciones"})],
    "sin_herramienta": [], "sin_herramienta_2": [], "sin_herramienta_3": [],   # P22: tres casos donde no debe llamar
}
POR_PROMPT = {p.prompt: p.id for p in R.PROBES}


def modelo(*, nativo=True, estructurado=True, rompe=(), tipos_sucios=False):
    async def chat(messages, opts):
        prompt = next(m["content"] for m in reversed(messages) if m["role"] == "user")
        pid = POR_PROMPT[prompt]
        calls = [{"name": n, "arguments": dict(a)} for n, a in SOL[pid]]
        if tipos_sucios and pid == "entero":
            calls[0]["arguments"]["minutes"] = "10"                       # número como texto: la coerción lo arregla
        es_nativo = "tools" in opts
        ok = (nativo if es_nativo else estructurado) and pid not in rompe
        if not ok:
            calls = [{"name": "get_weather", "arguments": {"ciudad": "?"}}] if not pid.startswith("sin_herramienta") else \
                [{"name": "get_weather", "arguments": {"city": "x"}}]
        if es_nativo:
            return ModelReply("", calls)
        return ModelReply(json.dumps({"message": "", "tool_calls": calls}))
    return chat


def test_hay_12_sondas_con_ids_unicos():
    assert len(R.PROBES) == 14 and len({p.id for p in R.PROBES}) == 14


def test_modelo_perfecto_es_fiable_en_nativo():
    ficha = run(R.assess(modelo(), "m", declared_tools=True))
    assert ficha.recommended_mode == "native" and ficha.tools_rating == "fiable"
    assert ficha.native["passed"] == 14 and ficha.structured["passed"] == 14


def test_la_coercion_cuenta_pero_se_distingue():
    r = run(R.run_mode(modelo(tipos_sucios=True), "native"))
    assert r.passed == 14 and r.coerced == 1


def test_nativo_roto_pasa_a_estructurado_y_lo_explica():
    ficha = run(R.assess(modelo(nativo=False), "m", declared_tools=True))
    assert ficha.recommended_mode == "structured" and ficha.native_rating == "no"
    assert "nativo" in ficha.reason and ficha.tools_rating == "fiable"          # fiable EN el modo elegido; el motivo dice cuál


def test_sin_herramientas_declaradas_no_prueba_el_nativo():
    ficha = run(R.assess(modelo(), "m", declared_tools=False))
    assert ficha.native is None and ficha.recommended_mode == "structured" and ficha.tools_rating == "fiable"


def test_ni_nativo_ni_estructurado_cae_a_texto():
    ficha = run(R.assess(modelo(nativo=False, estructurado=False), "m", declared_tools=True))
    assert ficha.recommended_mode == "text" and ficha.tools_rating == "no" and "bloques de texto" in ficha.reason


def test_irregular_se_nota():
    r = run(R.run_mode(modelo(rompe=("string", "enum", "ruta", "lista", "decimal")), "native"))
    assert r.passed == 9 and R.rating(r.rate) == "irregular" and set(r.failures) == {"string", "enum", "ruta", "lista", "decimal"}


def test_una_excepcion_del_modelo_cuenta_como_fallo():
    async def roto(messages, opts):
        raise RuntimeError("500")
    r = run(R.run_mode(roto, "native"))
    assert r.passed == 0 and len(r.failures) == 14


def test_el_almacen_versiona_las_fichas(tmp_path):
    st = R.ProfileStore(tmp_path / "p.json")
    f = run(R.assess(modelo(), "m", declared_tools=True))
    st.put(f)
    assert st.get("m")["recommended_mode"] == "native" and st.get("otro") is None
    d = json.loads((tmp_path / "p.json").read_text())
    d["m"]["probe_version"] = 0
    (tmp_path / "p.json").write_text(json.dumps(d))
    assert st.get("m") is None                                   # una ficha de una versión antigua de la prueba no vale


def test_api_ficha_y_modo_por_defecto_del_trabajo(tmp_path, monkeypatch):
    import app.routes.agent as ar
    from app.agent.capabilities import ModelCaps
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "w"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    (tmp_path / "w").mkdir()
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: modelo(nativo=False))

    async def caps(*a, **k):
        return ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)
    from fastapi.testclient import TestClient

    from app import create_app
    with TestClient(create_app()) as c:
        assert c.get("/api/agent/reliability", params={"model": "m"}).json()["status"] == "none"
        assert c.post("/api/agent/reliability", json={"model": "m"}).json()["status"] == "running"
        for _ in range(100):
            r = c.get("/api/agent/reliability", params={"model": "m"}).json()
            if r["status"] != "running":
                break
            time.sleep(0.05)
        assert r["status"] == "done" and r["profile"]["recommended_mode"] == "structured"
        j = c.post("/api/agent/jobs", json={"model": "m", "messages": [{"role": "user", "content": "hola"}]}).json()
        assert j["tool_mode"] == "structured" and "nativo" in j["tool_mode_reason"]                 # decide la ficha
        for _ in range(100):                                    # la carpeta es de la primera tarea hasta que acaba (409 err.folder_busy)
            if c.get(f"/api/agent/jobs/{j['job_id']}").json()["status"] not in ("running", "waiting_approval"):
                break
            time.sleep(0.05)
        j2 = c.post("/api/agent/jobs", json={"model": "m", "tool_mode": "text",
                                             "messages": [{"role": "user", "content": "hola"}]}).json()
        assert j2["tool_mode"] == "text"                                                            # lo explícito manda
        assert c.post("/api/agent/reliability", json={}).status_code == 400
