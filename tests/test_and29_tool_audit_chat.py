"""Cabo suelto de AND-92: routes/chat.py rellena SessionState.tool_audit con una entrada por llamada (sin args/resultados/secretos)."""
import inspect
import json

from app.core.permissions import SessionState
from app.routes import chat

SECRETO = "sk-" + "W" * 30


def test_una_entrada_por_llamada_con_props_y_decision():
    ses = SessionState()
    chat._audit_tool_call(ses, "web_search", "allow")
    chat._audit_file_actions(ses, [
        {"action": "write", "ok": True, "detail": "creado", "path": f"notas/{SECRETO}.md"},
        {"action": "delete", "ok": False, "needs_approval": True, "digest": "d1", "detail": "Pendiente", "path": "x"},
        {"action": "write", "ok": False, "detail": "No se hizo: fuera del proyecto", "path": "../x"},
        {"action": "mcp", "ok": False, "needs_approval": True, "tool": "mcp__srv__enviar", "detail": "tok=" + SECRETO},
        {"action": "stop", "ok": False, "detail": "Me detuve", "path": ""},
    ])
    calls = ses.tool_audit["calls"]
    assert [(c["tool"], c["decision"]) for c in calls] == [("web_search", "allow"), ("write", "allow"), ("delete", "ask"),
                                                           ("write", "deny"), ("mcp__srv__enviar", "ask")]
    assert calls[0]["props"] == ["external", "untrusted"]
    assert calls[4]["props"] == ["external", "private", "untrusted"]                      # MCP sin clasificar: lo peor
    assert all(set(c) == {"tool", "props", "decision"} for c in calls)                    # nada de rutas, args ni resultados
    assert SECRETO not in json.dumps(ses.as_dict()) and "notas/" not in json.dumps(ses.tool_audit)


def test_conserva_el_informe_de_conjunto_y_acota():
    ses = SessionState(tool_audit={"trifecta": True, "risk": "alto"})
    for _ in range(chat.MAX_TOOL_AUDIT + 10):
        chat._audit_tool_call(ses, "web_search", "allow")
    assert ses.tool_audit["trifecta"] is True and len(ses.tool_audit["calls"]) == chat.MAX_TOOL_AUDIT
    assert ses.as_dict()["tool_audit"]["risk"] == "alto"


def test_incognito_y_entradas_invalidas_no_registran():
    ses = SessionState()
    chat._audit_tool_call(ses, "web_search", "allow", incognito=True)
    chat._audit_file_actions(ses, [{"action": "write", "ok": True}], incognito=True)
    chat._audit_tool_call(ses, "", "allow")
    chat._audit_tool_call(ses, "x", "quizas")
    chat._audit_tool_call(None, "x", "allow")
    assert ses.tool_audit is None


def test_chat_lo_invoca_en_el_camino_de_streaming():
    src = inspect.getsource(chat.chat)
    assert '_audit_tool_call(_ses, "web_search"' in src and "_audit_file_actions(_ses, _fa" in src
    assert src.index("_audit_file_actions(_ses, _fa") < src.index('meta["session_risk"] = _ses.as_dict()', src.index("_audit_file_actions"))
