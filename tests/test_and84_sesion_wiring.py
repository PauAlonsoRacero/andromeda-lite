"""AND-84 — el cableado real pasa session_id al plan: congelado por sesión, aislado entre sesiones, modelos y perfiles."""
import types

import pytest

from app.core import streaming as ST
from app.mcp import mode as M
from app.mcp.protocol import MCPTool
from app.routes.chat import _toolset_sid


def _t(n, d):
    return MCPTool(name=n, description=d, server_id="s",
                   input_schema={"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]})


CAT = [_t("buscar_notas", "busca notas guardadas"), _t("listar_tareas", "lista tareas pendientes"),
       _t("resumir_texto", "resume un texto largo"), _t("convertir_unidades", "convierte unidades")]


@pytest.fixture(autouse=True)
def _limpio(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_TOOLSET_FREEZE", raising=False)
    monkeypatch.delenv("ANDROMEDA_FOOTPRINT", raising=False)
    M._SESSIONS.clear()
    yield
    M._SESSIONS.clear()


def _req(prompt, history=(), project=None):
    return types.SimpleNamespace(prompt=prompt, conversation_history=list(history), project_id=project)


def test_id_estable_entre_turnos_y_distinto_entre_conversaciones():
    t1 = _toolset_sid(_req("busca mis notas"))
    t2 = _toolset_sid(_req("y ahora resume", [{"role": "user", "content": "busca mis notas"},
                                               {"role": "assistant", "content": "hecho"}]))
    otra = _toolset_sid(_req("hola, otra conversacion"))
    assert t1 == t2 and t1 != otra
    assert _toolset_sid(_req("busca mis notas", project="p1")) != t1
    assert _toolset_sid(_req("  ")) is None


def test_clave_sin_sesion_es_none_y_modelo_o_perfil_la_cambian(monkeypatch):
    assert ST.toolset_session_key({}, "m:8b") is None
    base = ST.toolset_session_key({"session_id": "S"}, "m:8b")
    assert base != ST.toolset_session_key({"session_id": "S"}, "otro:7b")
    monkeypatch.setenv("ANDROMEDA_FOOTPRINT", "minimal")
    assert ST.toolset_session_key({"session_id": "S"}, "m:8b") != base


def test_conjunto_congelado_dentro_de_la_sesion_y_no_heredado():
    k = ST.toolset_session_key({"session_id": "S1"}, "m:8b")
    a = M.plan_for_session(CAT, "busca mis notas", "m:8b", session_id=k)
    b = M.plan_for_session(CAT, "convierte unidades", "m:8b", session_id=k)
    assert [t.name for t in a[1]] == [t.name for t in b[1]]
    # otra sesión: selecciona por su propio mensaje
    k2 = ST.toolset_session_key({"session_id": "S2"}, "m:8b")
    c = M.plan_for_session(CAT, "convierte unidades", "m:8b", session_id=k2)
    assert [t.name for t in c[1]] == [t.name for t in M.plan(CAT, "convierte unidades", "m:8b")[1]]


def test_cambiar_de_modelo_no_hereda_el_congelado():
    cfg = {"session_id": "S1"}
    M.plan_for_session(CAT, "busca mis notas", "m:8b", session_id=ST.toolset_session_key(cfg, "m:8b"))
    k2 = ST.toolset_session_key(cfg, "otro:7b")
    assert M.session_state(k2) is None
    d = M.plan_for_session(CAT, "convierte unidades", "otro:7b", session_id=k2)
    assert [t.name for t in d[1]] == [t.name for t in M.plan(CAT, "convierte unidades", "otro:7b")[1]]


def test_chat_y_executor_pasan_session_id():
    import inspect
    from app.core import executor as EX
    from app.routes import chat as CH
    assert "session_id=_ts_key(config, specialist.model_name)" in inspect.getsource(EX)
    assert '"session_id":         _toolset_sid(chat_request)' in inspect.getsource(CH)
