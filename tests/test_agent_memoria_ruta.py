"""Por la ruta real /api/agent/jobs: el agente guarda, corrige y olvida en la memoria (antes no hacía NADA)."""
import time

from app.agent.loop import ModelReply


def _cliente(tmp_path, monkeypatch, replies):
    import app.routes.agent as ar
    from app.agent import capabilities as caps_mod
    (tmp_path / "ws").mkdir(exist_ok=True)
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    it = iter(replies)
    vistos = []

    def fabrica(base, model, **k):
        async def chat(messages, opts):
            vistos.append(messages)
            return next(it, ModelReply("hecho"))
        return chat
    monkeypatch.setattr(ar, "make_chat", fabrica)

    async def caps(*a, **k):
        return caps_mod.ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)
    ar._METERS.clear()
    from fastapi.testclient import TestClient

    from app import create_app
    return TestClient(create_app()), vistos


def _correr(c, texto, **extra):
    jid = c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": texto}], "model": "m", "conv_id": "t1", **extra}).json()["job_id"]
    end = time.time() + 10
    while time.time() < end:
        p = c.get(f"/api/agent/jobs/{jid}").json()
        if p["status"] in ("done", "error", "cancelled"):
            return p
        time.sleep(0.05)
    raise AssertionError("el trabajo no terminó")


def test_recuerda_que_se_guarda_tras_el_turno_en_modo_agente(tmp_path, monkeypatch):
    c, _ = _cliente(tmp_path, monkeypatch, [ModelReply("Anotado.")])
    with c:
        _correr(c, "Recuerda que mi comida favorita es la paella")
        assert any("paella" in v.lower() for v in c.app.state.memory_profile.get()["facts"].values())


def test_el_modelo_puede_escribir_corregir_y_olvidar_sin_flags_ni_aprobacion(tmp_path, monkeypatch):
    llamadas = [ModelReply("", [{"name": "memory_write", "arguments": {"path": "tu/perfil", "line": "Trabajo como técnico en Aritex"}}]),
                ModelReply("", [{"name": "memory_edit", "arguments": {"old": "aritex", "new": "Trabajo como técnico en otra empresa"}}]),
                ModelReply("", [{"name": "memory_forget", "arguments": {"query": "otra empresa"}}]),
                ModelReply("listo")]
    c, _ = _cliente(tmp_path, monkeypatch, llamadas)
    with c:
        p = _correr(c, "usa tu memoria")
        assert p["status"] == "done"
        tools = [e for e in p["events"] if e["type"] == "tool"]
        assert [(t["name"], t["ok"]) for t in tools] == [("memory_write", True), ("memory_edit", True), ("memory_forget", True)]
        assert not [e for e in p["events"] if e["type"] == "approval"]
        assert not c.app.state.memory_profile.get()["facts"]


def test_olvida_que_se_ejecuta_antes_de_responder_y_el_modelo_lo_sabe(tmp_path, monkeypatch):
    c, vistos = _cliente(tmp_path, monkeypatch, [ModelReply("Hecho.")])
    with c:
        c.app.state.memory_profile.upsert_fact("gustos:azul", "Me gusta el color azul")
        _correr(c, "olvida que me gusta el azul")
        assert not c.app.state.memory_profile.get()["facts"]
        assert any("olvidado" in str(m.get("content", "")).lower() for m in vistos[0] if m.get("role") == "system")


def test_incognito_no_guarda_ni_ofrece_memoria(tmp_path, monkeypatch):
    c, _ = _cliente(tmp_path, monkeypatch, [ModelReply("ok")])
    with c:
        _correr(c, "Recuerda que mi comida favorita es la paella", incognito=True)
        assert not c.app.state.memory_profile.get()["facts"]
