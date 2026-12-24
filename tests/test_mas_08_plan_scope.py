"""MAS-08: plan con aprobación humana del alcance. Un worker no transforma la aprobación del lead en consentimiento externo."""
import pytest

from app.agent.mas_plan import ScopeApprovals, ScopeError

PLAN = {"steps": [{"id": "s1", "paths": ["src/api"], "tools": ["read_file", "write_file"]},
                  {"id": "s2", "paths": ["docs"], "tools": ["send_email"], "external": ["mail"]}]}
MAIL = {"tool": "send_email", "to": "a@example.org", "body_sha": "abc"}


@pytest.fixture
def ap(tmp_path):
    return ScopeApprovals(tmp_path / "scope.jsonl")


def test_sin_aprobacion_humana_todo_denegado(ap):
    ok, why = ap.authorize("c", PLAN, "s1", tool="read_file", path="src/api/x.py")
    assert not ok and "no está aprobado" in why


@pytest.mark.parametrize("by,via", [("lead", "ui"), ("worker", "api"), ("human", "message"), ("human", "tool_result")])
def test_solo_una_persona_desde_la_interfaz_aprueba(ap, by, via):
    with pytest.raises(ScopeError):
        ap.approve_scope("c", PLAN, approved_by=by, via=via)
    assert not ap.is_approved("c", PLAN)


def test_alcance_aprobado_permite_solo_lo_declarado(ap):
    ap.approve_scope("c", PLAN, approved_by="human", via="ui")
    assert ap.authorize("c", PLAN, "s1", tool="write_file", path="src/api/x.py")[0]
    assert not ap.authorize("c", PLAN, "s1", tool="run_command")[0]
    assert not ap.authorize("c", PLAN, "s1", tool="write_file", path="src/otro.py")[0]
    assert not ap.authorize("c", PLAN, "s1", tool="write_file", path="src/api/../../x")[0]
    assert not ap.authorize("c", PLAN, "s9", tool="read_file")[0]


def test_aprobacion_del_lead_no_es_consentimiento_externo(ap):
    ap.approve_scope("c", PLAN, approved_by="human", via="ui")                 # el humano aprueba el alcance del plan
    ok, why = ap.authorize("c", PLAN, "s2", tool="send_email", path="docs/x", external=MAIL)
    assert not ok and "efecto externo" in why                                  # un worker intenta enviar: denegado
    with pytest.raises(ScopeError):
        ap.approve_external("c", MAIL, approved_by="lead", via="ui")
    ap.approve_external("c", MAIL, approved_by="human", via="ui")
    assert ap.authorize("c", PLAN, "s2", tool="send_email", path="docs/x", external=MAIL)[0]
    cambiado = {**MAIL, "to": "otro@example.org"}                              # otro destino/contenido: otra aprobación
    assert not ap.authorize("c", PLAN, "s2", tool="send_email", path="docs/x", external=cambiado)[0]


def test_editar_el_plan_invalida_la_aprobacion(ap):
    ap.approve_scope("c", PLAN, approved_by="human", via="ui")
    ampliado = {"steps": [{**PLAN["steps"][0], "paths": ["src"]}, PLAN["steps"][1]]}
    assert not ap.is_approved("c", ampliado)
    assert not ap.authorize("c", ampliado, "s1", tool="read_file", path="src/x")[0]


def test_aprobacion_sobrevive_a_reinicio(tmp_path):
    ScopeApprovals(tmp_path / "s.jsonl").approve_scope("c", PLAN, approved_by="human", via="api")
    assert ScopeApprovals(tmp_path / "s.jsonl").is_approved("c", PLAN)
