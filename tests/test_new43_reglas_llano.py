"""NEW-43 — Reglas en lenguaje llano compiladas a políticas declarativas.

Aceptación: una regla escrita en español produce una política visible; una acción que la infringe se bloquea; las reglas
contradictorias se detectan antes de activarse. Además: inglés, horarios en el motor, ambigüedad → aclaración, la traducción
confirmada es la que se activa (huella) y la aplica el motor determinista (núcleo y agente), no el modelo.
"""
from datetime import datetime

import pytest

from app.core import plain_rules as pr

LUNES_10 = datetime(2026, 11, 16, 10, 0)
LUNES_23 = datetime(2026, 11, 16, 23, 0)
SABADO_10 = datetime(2026, 11, 21, 10, 0)


@pytest.fixture
def datos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_GUARD", "0")
    (tmp_path / "datos").mkdir()
    return tmp_path / "datos"


def _activa(datos, texto):
    c = pr.compile_rule(texto)
    assert c.ok, c.clarify
    return pr.RuleStore(datos).add(texto, c.fingerprint, approved_by="human", via="ui")


# ── traducción visible (español e inglés) ───────────────────────────────────────────────────────
@pytest.mark.parametrize("texto,accion,objetivo", [
    ("nunca enviar un presupuesto sin mi sí", "ask", "commitment:quote"),
    ("Nunca ejecutar comandos después de las 22:00", "deny", "run_command"),
    ("pregúntame antes de borrar archivos fuera de src/", "ask", "delete"),
    ("no pagues más de 100 €", "deny", "commitment:pay"),
    ("never send a quote without my approval", "ask", "commitment:quote"),
    ("never run commands on weekends", "deny", "run_command"),
    ("never pay more than 100 dollars", "deny", "commitment:pay"),
    ("block downloads except from python.org", "deny", "fetch_url"),
])
def test_regla_produce_politica_visible(texto, accion, objetivo):
    c = pr.compile_rule(texto)
    assert c.ok, c.clarify
    assert c.rule["action"] == accion and objetivo in c.rule["targets"]
    assert c.translation and c.fingerprint
    pr.validate_rule(c.rule)                                         # misma forma que acepta policy.yaml


def test_traduccion_es_legible_y_en_el_idioma():
    es = pr.compile_rule("nunca enviar un presupuesto sin mi sí")
    assert es.lang == "es" and es.translation.startswith("Preguntarte antes de") and "presupuestos" in es.translation
    en = pr.compile_rule("never run commands after 10pm")
    assert en.lang == "en" and en.translation.startswith("Block") and "22:00" in en.translation


# ── ambigüedad ──────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("texto", [
    "no hagas cosas peligrosas", "a veces pregúntame", "no ejecutes comandos por la noche", "never pay expensive things",
    "sé prudente", "nunca borrar; nunca publicar", "从不发送报价", "", "don't do suspicious stuff",
    "nunca ejecutar comandos fuera de horario",
])
def test_reglas_ambiguas_se_rechazan_con_aclaracion(texto):
    c = pr.compile_rule(texto)
    assert not c.ok and c.clarify and not c.rule


# ── aplicación determinista ─────────────────────────────────────────────────────────────────────
def test_horarios_en_el_motor():
    r = pr.compile_rule("nunca ejecutar comandos entre las 22:00 y las 7:00").rule
    assert pr.applies(r, "run_command", {"command": "ls"}, LUNES_23)
    assert pr.applies(r, "run_command", {"command": "ls"}, datetime(2026, 11, 17, 6, 30))       # cruza la medianoche
    assert not pr.applies(r, "run_command", {"command": "ls"}, LUNES_10)
    fin = pr.compile_rule("never run commands on weekends").rule
    assert pr.applies(fin, "run_command", {}, SABADO_10) and not pr.applies(fin, "run_command", {}, LUNES_10)
    fuera = pr.compile_rule("nunca ejecutar comandos fuera de 9:00 a 18:00").rule
    assert pr.applies(fuera, "run_command", {}, LUNES_23) and not pr.applies(fuera, "run_command", {}, LUNES_10)


def test_importe_destinatarios_y_rutas():
    pago = pr.compile_rule("no pagues más de 100 €").rule
    assert pr.applies(pago, "mcp__bank__create_payment", {"payee": "a@b.es", "amount": "250", "currency": "EUR"})
    assert not pr.applies(pago, "mcp__bank__create_payment", {"payee": "a@b.es", "amount": "50", "currency": "EUR"})
    assert pr.applies(pago, "mcp__bank__create_payment", {"payee": "a@b.es", "amount": "cien", "currency": "EUR"})   # ilegible: aplica
    correo = pr.compile_rule("never send emails to anyone outside @acme.com").rule
    assert pr.applies(correo, "mcp__gmail__send_email", {"to": "x@otra.com", "body": "hola"})
    assert not pr.applies(correo, "mcp__gmail__send_email", {"to": "ana@acme.com", "body": "hola"})
    borrar = pr.compile_rule("pregúntame antes de borrar archivos fuera de src/").rule
    assert pr.applies(borrar, "delete_file", {"path": "docs/a.md"}) and not pr.applies(borrar, "delete", {"path": "src/a.py"})


def test_accion_que_infringe_se_bloquea_en_el_nucleo(datos, monkeypatch):
    from app.core import permissions as P
    from app.core import policy_decl
    monkeypatch.setattr(pr, "_now", lambda: LUNES_23)
    _activa(datos, "nunca ejecutar comandos después de las 22:00")
    _activa(datos, "nunca enviar un presupuesto sin mi sí")
    pol = P.Policy(approval=P.Approval.ASK_ON_RISK, decl=policy_decl.load(None, datos))
    d = P.decide(P.ToolCall("model", "run_command", {"command": "ls"}), pol)
    assert d.kind == "deny" and "regla" in d.reason
    # La regla no depende del modelo: tampoco la salta una llamada del usuario ni una plantilla de compromiso
    assert P.decide(P.ToolCall("user", "run_command", {"command": "ls"}), pol).kind == "deny"
    from app.core import commitments
    commitments.CommitmentStore(datos).add_template({"kind": "quote", "max_amount": 5000, "allowed_recipients": ["@c.es"]},
                                                    approved_by="human", via="ui")
    q = P.decide(P.ToolCall("model", "mcp__crm__send_quote", {"to": "a@c.es", "amount": "10"}), P.Policy(decl=policy_decl.load(None, datos)))
    assert q.kind == "ask" and "presupuesto" in q.reason
    monkeypatch.setattr(pr, "_now", lambda: LUNES_10)
    assert P.decide(P.ToolCall("model", "run_command", {"command": "ls"}), pol).kind == "ask"   # fuera de horario: lo normal (preguntar)


def test_accion_que_infringe_se_bloquea_en_el_agente(datos, tmp_path):
    from app.agent.permissions import PermissionEngine, parse_rule
    from app.agent.tools import Tool, ToolRegistry
    from app.core.workspace import Workspace
    _activa(datos, "nunca borrar archivos")
    reg = ToolRegistry()
    reg.register(Tool("delete", "borra", {}, lambda c, a: "ok", category="files", danger="destructive"))
    (tmp_path / "ws").mkdir()
    eng = PermissionEngine(reg, Workspace(tmp_path / "ws"), mode="accept_edits", rules=[parse_rule("allow:delete")])
    d = eng.decide("delete", {"path": "a.txt"})
    assert d.action == "deny" and "regla" in d.reason                 # una regla «allow» del agente no la salta


def test_regla_en_policy_yaml_con_horario(datos):
    from app.core import policy_decl
    (datos / "policy.yaml").write_text("rules:\n  - {action: deny, targets: [run_command], when: {from: 1320, to: 420}}\n", encoding="utf-8")
    pol = policy_decl.load(None, datos)
    assert pr.verdict(pol.rules, "run_command", {}, LUNES_23)[0] == "deny"
    (datos / "policy.yaml").write_text("rules:\n  - {action: deny, targets: [run_command], modelo_decide: true}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        policy_decl.load(None, datos)


# ── confirmación y conflictos ───────────────────────────────────────────────────────────────────
def test_solo_se_activa_la_traduccion_confirmada(datos):
    st = pr.RuleStore(datos)
    with pytest.raises(pr.RuleError):
        st.add("nunca borrar archivos", "huella-de-otra-cosa", approved_by="human", via="ui")
    c = pr.compile_rule("nunca borrar archivos")
    with pytest.raises(pr.RuleError):
        st.add("nunca borrar archivos", c.fingerprint, approved_by="model", via="tool")
    assert st.list() == []


def test_reglas_contradictorias_se_detectan_antes_de_activarse(datos):
    _activa(datos, "nunca ejecutar comandos")
    nueva = pr.compile_rule("permite ejecutar comandos")
    cf, _ = pr.conflicts(nueva.rule, pr.RuleStore(datos).list())
    assert cf and "contradice" in cf[0]
    with pytest.raises(pr.RuleError):
        pr.RuleStore(datos).add(nueva.text, nueva.fingerprint, approved_by="human", via="ui")
    assert len(pr.RuleStore(datos).list()) == 1
    # Franjas que no se solapan no chocan
    a = pr.compile_rule("nunca publicar entre las 23:00 y las 7:00").rule
    b = pr.compile_rule("permite publicar entre las 9:00 y las 18:00").rule
    assert pr.conflicts(b, [{"rule": a, "text": "x"}])[0] == []
    # Contra policy.yaml
    cf, _ = pr.conflicts(nueva.rule, [], {"run_command": "deny"})
    assert cf and "policy.yaml" in cf[0]
    # Duplicado → aviso
    _, warn = pr.conflicts(pr.compile_rule("nunca ejecutar comandos").rule, pr.RuleStore(datos).list())
    assert warn


def test_activar_regla_invalida_aprobaciones_pendientes(datos):
    from app.core import permissions as P
    from app.core import policy_decl
    antes = P.policy_signature(P.Policy(decl=policy_decl.load(None, datos)))
    _activa(datos, "nunca borrar archivos")
    assert P.policy_signature(P.Policy(decl=policy_decl.load(None, datos))) != antes


# ── HTTP ────────────────────────────────────────────────────────────────────────────────────────
def test_rutas_http_de_reglas(datos, tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient
    from app import create_app
    cl = TestClient(create_app())
    r = cl.post("/api/rules/compile", json={"text": "nunca enviar un presupuesto sin mi sí"})
    b = r.json()
    assert r.status_code == 200 and b["ok"] and b["rule"]["action"] == "ask" and b["translation"] and b["conflicts"] == []
    assert b["examples"]
    assert cl.post("/api/rules/compile", json={"text": "no hagas cosas peligrosas"}).json()["clarify"]
    assert cl.post("/api/rules", json={"text": b["text"], "fingerprint": "otra"}).status_code == 400
    r = cl.post("/api/rules", json={"text": b["text"], "fingerprint": b["fingerprint"]})
    assert r.status_code == 200
    rid = r.json()["rule"]["id"]
    assert [x["id"] for x in cl.get("/api/rules").json()["rules"]] == [rid]
    neg = cl.post("/api/rules/compile", json={"text": "nunca ejecutar comandos"}).json()
    assert cl.post("/api/rules", json={"text": neg["text"], "fingerprint": neg["fingerprint"]}).status_code == 200
    choca = cl.post("/api/rules/compile", json={"text": "permite ejecutar comandos"}).json()
    assert choca["conflicts"]
    assert cl.post("/api/rules", json={"text": choca["text"], "fingerprint": choca["fingerprint"]}).status_code == 409
    t = cl.post("/api/rules/test", json={"id": rid, "cases": [
        {"tool": "mcp__crm__send_quote", "args": {"to": "a@b.es", "amount": "5"}, "expect": "ask"},
        {"tool": "read_file", "args": {"path": "a"}, "expect": "allow"}]}).json()
    assert t["ok"]
    assert cl.post("/api/rules/test", json={"text": "nunca ejecutar comandos después de las 22:00",
                                            "cases": [{"tool": "run_command", "at": "2026-11-16T23:00", "expect": "deny"},
                                                      {"tool": "run_command", "at": "2026-11-16T10:00", "expect": "allow"}]}).json()["ok"]
    assert cl.patch(f"/api/rules/{rid}", json={"enabled": False}).status_code == 200
    assert cl.get("/api/rules").json()["rules"][0]["enabled"] is False
    assert cl.delete(f"/api/rules/{rid}").status_code == 200
    assert cl.delete(f"/api/rules/{rid}").status_code == 404
