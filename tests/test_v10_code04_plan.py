"""CODE-04: el plan que se ejecuta es el aprobado (huella); un plan editado exige nueva aprobación; la decisión queda auditada."""
import json

import pytest
from fastapi.testclient import TestClient

from app.agent.plan_approval import PlanApprovals, fingerprint, parse_steps

PLAN = "1. Leer src/app.py\n2. Añadir la función saludo\n3. Ejecutar las pruebas"


def test_huella_estable_e_insensible_al_espaciado():
    assert fingerprint(PLAN) == fingerprint("  1. Leer  src/app.py\r\n2. Añadir la función saludo \n\n3. Ejecutar las pruebas\n")
    assert fingerprint(PLAN) != fingerprint(PLAN.replace("saludo", "despedida"))


def test_parse_steps():
    assert parse_steps(PLAN) == ["Leer src/app.py", "Añadir la función saludo", "Ejecutar las pruebas"]
    assert parse_steps("- uno\n* dos\ntexto suelto") == ["uno", "dos"]
    assert parse_steps("") == []


def test_aprobar_registra_y_autoriza_solo_ese_plan(tmp_path):
    a = PlanApprovals(tmp_path / "p.jsonl")
    r = a.decide("c1", "approve", PLAN, PLAN)
    assert r["status"] == "approved" and r["edited"] is False and r["fp"] == fingerprint(PLAN)
    assert a.is_approved("c1", PLAN, r["fp"])
    assert not a.is_approved("c1", PLAN + "\n4. Borrar todo", r["fp"])          # el texto no coincide con la huella
    assert not a.is_approved("otra", PLAN, r["fp"])                            # otra conversación
    assert not a.is_approved("c1", PLAN, "")


def test_plan_editado_es_otra_huella_y_se_marca(tmp_path):
    a = PlanApprovals(tmp_path / "p.jsonl")
    editado = PLAN.replace("Ejecutar las pruebas", "Ejecutar las pruebas y el linter")
    r = a.decide("c1", "approve", PLAN, editado)
    assert r["edited"] is True and r["fp"] == fingerprint(editado) and r["proposed_fp"] == fingerprint(PLAN)
    assert not a.is_approved("c1", PLAN, fingerprint(PLAN))                    # lo original NO quedó aprobado


def test_rechazo_no_autoriza_nada(tmp_path):
    a = PlanApprovals(tmp_path / "p.jsonl")
    r = a.decide("c1", "reject", PLAN, PLAN)
    assert r["status"] == "rejected"
    assert not a.is_approved("c1", PLAN, fingerprint(PLAN))


def test_decision_auditada_sin_el_texto_del_plan(tmp_path):
    a = PlanApprovals(tmp_path / "p.jsonl")
    a.decide("c1", "approve", PLAN, PLAN.replace("saludo", "adios"))
    a.decide("c1", "reject", PLAN, PLAN)
    filas = [json.loads(x) for x in (tmp_path / "p.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [f["decision"] for f in filas] == ["approve", "reject"]
    assert filas[0]["edited"] is True and filas[0]["steps"] == 3 and "ts" in filas[0]
    assert "saludo" not in json.dumps(filas) and "src/app.py" not in json.dumps(filas)     # solo huellas y recuentos


def test_incognito_no_escribe_disco(tmp_path):
    a = PlanApprovals(None)
    r = a.decide("c1", "approve", PLAN, PLAN)
    assert a.is_approved("c1", PLAN, r["fp"])
    assert not list(tmp_path.iterdir())


def test_aprobacion_sobrevive_al_reinicio_y_rechazar_la_retira(tmp_path):
    log = tmp_path / "p.jsonl"
    r = PlanApprovals(log).decide("c1", "approve", PLAN, PLAN)
    nuevo = PlanApprovals(log)                                                 # «reinicio»: otra instancia leyendo el mismo registro
    assert nuevo.is_approved("c1", PLAN, r["fp"])
    nuevo.decide("c1", "reject", PLAN, PLAN)
    assert not PlanApprovals(log).is_approved("c1", PLAN, r["fp"])


def test_aprobacion_caduca(tmp_path, monkeypatch):
    import app.agent.plan_approval as pa
    log = tmp_path / "p.jsonl"
    r = PlanApprovals(log).decide("c1", "approve", PLAN, PLAN)
    real = pa.time.time
    monkeypatch.setattr(pa.time, "time", lambda: real() + pa.TTL_S + 5)
    assert not PlanApprovals(log).is_approved("c1", PLAN, r["fp"])


def test_incognito_no_sobrevive(tmp_path):
    a = PlanApprovals(None)
    r = a.decide("c1", "approve", PLAN, PLAN)
    assert not PlanApprovals(None).is_approved("c1", PLAN, r["fp"])


def test_plan_en_prosa_tambien_se_aprueba(tmp_path):
    prosa = "Primero leeré el archivo y después añadiré la función; al final ejecutaré las pruebas."
    a = PlanApprovals(tmp_path / "p.jsonl")
    r = a.decide("c1", "approve", prosa, prosa)
    assert r["steps"] == 0 and a.is_approved("c1", prosa, r["fp"])


def test_decision_invalida(tmp_path):
    a = PlanApprovals(tmp_path / "p.jsonl")
    with pytest.raises(ValueError):
        a.decide("c1", "quizas", PLAN, PLAN)
    with pytest.raises(ValueError):
        a.decide("c1", "approve", "", "")


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir(exist_ok=True)
    from app import create_app
    app = create_app()
    return app, TestClient(app, base_url="http://127.0.0.1:8771")


def test_http_decision_y_arranque_exige_huella(tmp_path, monkeypatch):
    app, cl = _client(tmp_path, monkeypatch)
    with cl as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}
        r = c.post("/api/agent/plan/decision", headers=h, json={"conv_id": "c1", "decision": "approve", "proposed": PLAN, "plan": PLAN})
        assert r.status_code == 200 and r.json()["status"] == "approved"
        fp = r.json()["fp"]
        base = {"messages": [{"role": "user", "content": "hola"}], "model": "x", "mode": "act", "conv_id": "c1"}
        sin = c.post("/api/agent/jobs", headers=h, json={**base, "plan": PLAN})
        assert sin.status_code == 400 and "aprob" in sin.json()["detail"].lower()
        falsa = c.post("/api/agent/jobs", headers=h, json={**base, "plan": PLAN + "\n4. rm -rf", "plan_fp": fp})
        assert falsa.status_code == 400
        lista = c.get("/api/agent/plan/decisions", headers=h, params={"conv_id": "c1"}).json()
        assert [x["decision"] for x in lista["decisions"]] == ["approve"]
        mala = c.post("/api/agent/plan/decision", headers=h, json={"conv_id": "c1", "decision": "bypass", "proposed": PLAN, "plan": PLAN})
        assert mala.status_code == 400
