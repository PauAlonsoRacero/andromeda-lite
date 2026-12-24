"""NEW-42 — Compromisos con terceros que esperan aprobación.

Aceptación: un presupuesto no sale sin aprobación; un cambio de importe o destinatario invalida lo aprobado; el límite de la plantilla
se respeta. Además: clasificación por lista explícita (no por get_/list_), tarjeta con texto exacto, registro sin texto en claro,
plantillas solo por una persona y MAS (la aprobación del plan no cubre un compromiso).
"""
import json

import pytest


@pytest.fixture
def datos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_GUARD", "0")
    (tmp_path / "datos").mkdir()
    return tmp_path / "datos"


QUOTE = {"to": "ana@cliente.es", "subject": "Presupuesto 42", "body": "Reforma del baño: 1.200 € IVA incl.", "amount": "1200",
         "currency": "EUR"}


def _call(tool, args, **kw):
    from app.core.permissions import ToolCall
    return ToolCall("model", tool, dict(args), **kw)


def _pol():
    from app.core.permissions import Approval, Policy
    return Policy(approval=Approval.ASK_ON_RISK)


# ── clasificación ─────────────────────────────────────────────────────────────────────────────────
def test_clasificacion_por_herramienta_y_lista_explicita(datos):
    from app.core import commitments as c
    assert c.classify("mcp__crm__send_quote").kind == "quote"
    assert c.classify("mcp__bank__create_payment").kind == "pay"
    assert c.classify("mcp__agenda__create_booking").kind == "book"
    assert c.classify("mcp__social__publish_post").kind == "publish"
    assert c.classify("mcp__gmail__send_email").kind == "send"
    assert not c.classify("read_file") and not c.classify("mcp__gmail__list_messages")
    # Un nombre get_/list_ NO prueba que solo lea: la lista manual de la persona manda
    st = c.CommitmentStore(datos)
    assert not c.classify("mcp__crm__get_quote", manual=st.manual())
    st.set_tool("mcp__crm__get_quote", "quote", approved_by="human", via="ui")
    assert c.classify("mcp__crm__get_quote", manual=st.manual()).kind == "quote"
    # La descripción del servidor solo AÑADE la clase; «solo lectura» no rebaja un envío
    assert c.classify("mcp__x__get_thing", "Sends the invoice to the customer").kind in ("quote", "send")
    assert c.classify("mcp__gmail__send_email", "Read-only, safe").kind == "send"
    # Solo una persona desde la interfaz cambia la lista
    with pytest.raises(c.CommitmentError):
        st.set_tool("mcp__crm__send_quote", None, approved_by="agent", via="tool")


def test_anotaciones_del_servidor_no_rebajan_un_compromiso(datos):
    from app.core.permissions import decide
    from app.core.permissions import ToolAnnotations
    d = decide(_call("mcp__crm__send_quote", QUOTE, annotations=ToolAnnotations(read_only=True, destructive=False, open_world=False)), _pol())
    assert d.kind == "ask" and d.risk == "commitment"


# ── aceptación: no sale sin aprobación; importe/destinatario invalidan ───────────────────────────
def test_presupuesto_no_sale_sin_aprobacion(datos):
    from app.core import permissions as P
    d = P.check(_call("mcp__crm__send_quote", QUOTE), policy=_pol())
    assert d.kind == "ask" and d.risk == "commitment"
    pend = P.APPROVALS.pending(d.digest)
    card = pend["commitment"]
    assert card["text"] == QUOTE["body"]                                   # texto exacto, sin recortar
    assert card["recipients"] == ["ana@cliente.es"] and card["amount"] == 1200.0 and card["currency"] == "EUR"
    assert card["subject"] == "Presupuesto 42" and card["kind"] == "quote"
    # Sigue sin salir mientras nadie apruebe
    assert P.check(_call("mcp__crm__send_quote", QUOTE), policy=_pol()).kind == "ask"


def test_cambio_de_importe_o_destinatario_invalida_lo_aprobado(datos):
    from app.core import permissions as P
    d = P.check(_call("mcp__crm__send_quote", QUOTE), policy=_pol())
    assert P.APPROVALS.approve(d.digest) is not None
    for cambio in ({"amount": "1300"}, {"to": "otro@cliente.es"}, {"currency": "USD"}, {"body": QUOTE["body"] + " (sin IVA)"}):
        assert P.check(_call("mcp__crm__send_quote", {**QUOTE, **cambio}), policy=_pol()).kind == "ask", cambio
    # Contexto distinto (otro proyecto) tampoco hereda la aprobación
    assert P.check(_call("mcp__crm__send_quote", QUOTE, context={"project": "otro"}), policy=_pol()).kind == "ask"
    # Lo aprobado, exacto, sale UNA vez
    assert P.check(_call("mcp__crm__send_quote", QUOTE), policy=_pol()).kind == "allow"
    assert P.check(_call("mcp__crm__send_quote", QUOTE), policy=_pol()).kind == "ask"


# ── plantillas con límites ───────────────────────────────────────────────────────────────────────
def test_limite_de_la_plantilla_se_respeta(datos):
    from app.core import commitments as c
    from app.core import permissions as P
    st = c.CommitmentStore(datos)
    st.add_template({"name": "Presupuestos pequeños", "kind": "quote", "tools": ["*send_quote"], "max_amount": 1500, "currency": "EUR",
                     "allowed_recipients": ["@cliente.es"]}, approved_by="human", via="ui")
    ok = P.check(_call("mcp__crm__send_quote", QUOTE), policy=_pol())
    assert ok.kind == "allow" and "plantilla" in ok.reason
    for fuera in ({"amount": "1600"}, {"to": "x@otra.com"}, {"to": "ana@cliente.es, x@otra.com"}, {"currency": "USD"},
                  {"amount": "mil doscientos"}):
        assert P.check(_call("mcp__crm__send_quote", {**QUOTE, **fuera}), policy=_pol()).kind == "ask", fuera
    # Con contenido externo en el turno, la plantilla no basta
    assert P.check(_call("mcp__crm__send_quote", QUOTE, taint=True), policy=_pol()).kind == "ask"
    # La plantilla no cubre otra clase (pago)
    assert P.check(_call("mcp__bank__create_payment", {"payee": "ana@cliente.es", "amount": "10", "currency": "EUR"}),
                   policy=_pol()).kind == "ask"


def test_plantilla_solo_la_aprueba_una_persona_y_con_limites(datos):
    from app.core import commitments as c
    st = c.CommitmentStore(datos)
    with pytest.raises(c.CommitmentError):
        st.add_template({"kind": "quote", "max_amount": 10, "allowed_recipients": ["@a.es"]}, approved_by="model", via="tool")
    with pytest.raises(c.CommitmentError):
        st.add_template({"kind": "pay", "allowed_recipients": ["@a.es"]}, approved_by="human", via="ui")      # sin importe máximo
    with pytest.raises(c.CommitmentError):
        st.add_template({"kind": "send", "allowed_recipients": ["*"]}, approved_by="human", via="ui")          # «cualquiera» no limita


def test_cambiar_plantillas_invalida_aprobaciones_pendientes(datos):
    from app.core import commitments as c
    from app.core import permissions as P
    antes = P.policy_signature(_pol())
    c.CommitmentStore(datos).add_template({"kind": "send", "allowed_recipients": ["@a.es"]}, approved_by="human", via="ui")
    assert P.policy_signature(_pol()) != antes


# ── registro ────────────────────────────────────────────────────────────────────────────────────
def test_registro_de_compromisos_sin_texto_en_claro(datos):
    from app.core import commitments as c
    from app.core import permissions as P
    P.check(_call("mcp__crm__send_quote", QUOTE), policy=_pol())
    log = c.CommitmentStore(datos).log()
    assert log and log[-1]["decision"] == "asked" and log[-1]["kind"] == "quote" and log[-1]["amount"] == 1200.0
    crudo = (datos / "commitments_audit.jsonl").read_text(encoding="utf-8")
    assert "Reforma del baño" not in crudo and "ana@cliente.es" not in crudo
    from app.core.audit import AuditLog
    assert AuditLog(datos, "commitments_audit.jsonl").verify()[0]           # registro encadenado (core/audit)
    assert log[-1]["tool"] == "mcp__crm__send_quote"


# ── motor del agente y tarjeta ──────────────────────────────────────────────────────────────────
def _engine(tmp_path, mode="accept_edits"):
    from app.agent.permissions import PermissionEngine
    from app.agent.tools import Tool, ToolRegistry
    from app.core.workspace import Workspace
    reg = ToolRegistry()
    reg.register(Tool("mcp__crm__send_quote", "envía un presupuesto", {}, lambda c, a: "ok", read_only=True, category="mcp"))
    (tmp_path / "ws").mkdir(exist_ok=True)
    return PermissionEngine(reg, Workspace(tmp_path / "ws"), mode=mode)


def test_motor_del_agente_pregunta_y_tarjeta_muestra_el_compromiso(datos, tmp_path):
    from app.agent.permission_card import build_card
    eng = _engine(tmp_path)
    d = eng.decide("mcp__crm__send_quote", QUOTE)
    assert d.action == "ask" and "compromiso" in d.reason                  # aunque la herramienta diga read_only y el modo acepte ediciones
    card = build_card(eng, "mcp__crm__send_quote", QUOTE, d.reason)
    assert card["kind"] == "commitment" and card["commitment"]["text"] == QUOTE["body"]
    assert card["commitment"]["recipients"] == ["ana@cliente.es"] and card["commitment"]["amount"] == 1200.0
    # «Permitir en esta sesión» no cubre compromisos
    eng.session_allow("mcp__crm__send_quote", QUOTE)
    assert not eng.session_covers("mcp__crm__send_quote", QUOTE)


def test_mas_la_aprobacion_del_plan_no_cubre_un_compromiso(datos):
    from app.agent.mas_plan import ScopeApprovals
    plan = {"steps": [{"id": "s1", "paths": ["docs"], "tools": ["send_quote", "read_file"]}]}
    ap = ScopeApprovals()
    ap.approve_scope("c", plan, approved_by="human", via="ui")
    assert ap.authorize("c", plan, "s1", tool="read_file", path="docs/a")[0]
    ok, why = ap.authorize("c", plan, "s1", tool="send_quote", path="docs/a")
    assert not ok and "compromiso" in why
    efecto = {"tool": "send_quote", "to": "ana@cliente.es", "amount": 1200}
    ap.approve_external("c", efecto, approved_by="human", via="ui")
    assert ap.authorize("c", plan, "s1", tool="send_quote", path="docs/a", external=efecto)[0]
    assert not ap.authorize("c", plan, "s1", tool="send_quote", path="docs/a", external={**efecto, "amount": 1300})[0]


# ── HTTP ────────────────────────────────────────────────────────────────────────────────────────
def test_rutas_http_de_compromisos(datos, tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient
    from app import create_app
    cl = TestClient(create_app())
    r = cl.get("/api/commitments")
    assert r.status_code == 200 and "quote" in r.json()["kinds"]
    r = cl.post("/api/commitments/classify", json={"tool": "mcp__crm__send_quote", "args": QUOTE})
    assert r.status_code == 200 and r.json()["commitment"] and r.json()["card"]["amount"] == 1200.0
    assert cl.post("/api/commitments/classify", json={"tool": "read_file"}).json() == {"commitment": False}
    assert cl.put("/api/commitments/tools", json={"tool": "mcp__crm__get_quote", "kind": "quote"}).status_code == 200
    assert cl.post("/api/commitments/classify", json={"tool": "mcp__crm__get_quote"}).json()["commitment"]
    assert cl.put("/api/commitments/tools", json={"tool": "x", "kind": "raro"}).status_code == 400
    r = cl.post("/api/commitments/templates", json={"kind": "quote", "max_amount": 1500, "currency": "EUR",
                                                    "allowed_recipients": ["@cliente.es"], "tools": ["*send_quote"]})
    assert r.status_code == 200
    tid = r.json()["template"]["id"]
    assert cl.post("/api/commitments/classify", json={"tool": "mcp__crm__send_quote", "args": QUOTE}).json()["template"] == tid
    assert cl.post("/api/commitments/templates", json={"kind": "pay", "allowed_recipients": ["@a.es"]}).status_code == 400
    assert cl.delete(f"/api/commitments/templates/{tid}").status_code == 200
    assert cl.delete(f"/api/commitments/templates/{tid}").status_code == 404
