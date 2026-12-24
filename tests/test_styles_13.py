"""Estilos de respuesta (1.3)."""
import logging
from pathlib import Path

logging.disable(logging.CRITICAL)


def test_normal_no_gasta_tokens_y_desconocido_tampoco():
    from app.core.styles import STYLES, style_directive
    assert style_directive("normal") == "" and style_directive(None) == "" and style_directive("inventado") == ""
    assert all(style_directive(k) for k in STYLES if k != "normal")


def test_custom_se_recorta_y_normaliza_espacios():
    from app.core.styles import MAX_CUSTOM, style_directive
    d = style_directive("custom", "  habla   como\n un   pirata  " + "x" * 2000)
    assert d.startswith("Response style (set by the user): habla como un pirata")
    assert len(d) <= len("Response style (set by the user): ") + MAX_CUSTOM
    assert style_directive("custom", "   ") == ""


def test_el_estilo_va_tras_los_avisos_y_antes_de_la_skill():
    from app.core import prompt_builder as pb
    p = pb.PromptParts(message="hola", notice="AVISO", skill="SKILL", memory="MEM")
    pb.add_style(p, "concise")
    out = p.render()
    assert out.index("AVISO") < out.index("Response style: concise") < out.index("SKILL") < out.index("MEM") < out.index("hola")
    assert p.meta["style_used"] == "concise"


def test_ruta_de_chat_inyecta_el_estilo(tmp_path, monkeypatch):
    from app.observability import diagnostics as diag
    from tests.test_desktop_path import _client, _fake_model
    _fake_model(monkeypatch)
    with _client(tmp_path, monkeypatch) as c:
        c.app.state.registry.set_available_models(["qwen3:14b"])
        diag.set_enabled(True); diag.clear(); diag.set_content_logging(True)  # A1: estos tests inspeccionan el prompt
        c.post("/api/chat", json={"prompt": "explica los punteros", "stream": False, "response_style": "tutor"})
        c.post("/api/chat", json={"prompt": "explica las listas", "stream": False})
        prompts = [e["detail"] for e in diag.get_events() if e["category"] == "prompt"]
        diag.set_enabled(False)
    assert any("Response style: tutor" in p for p in prompts)
    assert not any("Response style" in p for p in prompts if "listas" in p)      # sin estilo, nada


def test_la_peticion_rechaza_un_estilo_enorme(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    with _client(tmp_path, monkeypatch) as c:
        r = c.post("/api/chat", json={"prompt": "hola", "stream": False, "response_style": "x" * 81})
        assert r.status_code == 422


def test_el_agente_recibe_el_estilo_como_capa_de_sistema(tmp_path, monkeypatch):
    """Va como un mensaje de sistema estable (no rompe la caché de prefijo), antes del historial."""
    import app.routes.agent as ag
    visto = {}

    class _Job:
        id = "j1"
    class _JM:
        def start(self, factory, checkpoint=None, **kw):
            return _Job()
        def save(self, *a, **k):
            pass
    async def caps(base, model):
        from app.agent.capabilities import ModelCaps
        return ModelCaps(tools=True)
    monkeypatch.setattr(ag, "model_capabilities", caps)
    orig = ag.approved_plan_messages
    from tests.test_desktop_path import _client
    with _client(tmp_path, monkeypatch) as c:
        c.app.state.agent_jobs = _JM()
        captured = {}
        real_start = _JM.start
        def start(self, factory, checkpoint=None, **kw):       # ACC-03: el arranque pasa también job_id y la reserva
            import inspect
            nl = inspect.getclosurevars(factory).nonlocals
            if "msgs" not in nl and "_run_loop" in nl:      # el bucle vive en una función interna
                nl = inspect.getclosurevars(nl["_run_loop"]).nonlocals
            captured["msgs"] = nl.get("msgs")
            return _Job()
        _JM.start = start
        r = c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": "hola"}], "model": "qwen3:14b",
                                            "mode": "act", "response_style": "concise"})
        _JM.start = real_start
        assert r.status_code == 200, r.text
    sistema = [m["content"] for m in captured["msgs"] if m["role"] == "system"]
    assert any("Response style: concise" in s for s in sistema)
    assert captured["msgs"][-1]["content"] == "hola"
