"""PMN-016: «Al retomar» desde eventos versionados. Eventos sintéticos; sin modelo real."""
from app.core import resume_brief as rb


def ev(seq, tipo, ts="2026-12-05T10:00:00Z", **p):
    return {"seq": seq, "type": tipo, "timestamp": ts, "payload": p}


def run(rid, evs, title="Tarea privada X"):
    return {"run_id": rid, "title": title, "events": evs}


def test_estado_sale_de_eventos_no_de_lenguaje_optimista():
    r = run("r1", [ev(1, "run.started", kind="chat"), ev(2, "message.delta", text="¡Ya está hecho y todos los tests pasan!")])
    b = rb.build([r])
    assert b["changes"][0]["state"] == "en_curso" and b["changes"][0]["verification"] == "sin_verificar"


def test_terminado_no_implica_verificado_y_test_ejecutado_si():
    r1 = run("r1", [ev(1, "run.started", kind="code"), ev(2, "run.completed")])
    r2 = run("r2", [ev(1, "run.started", kind="code"), ev(2, "tool.finished", call_id="c", tool="run_tests", ok=True), ev(3, "run.completed")])
    r3 = run("r3", [ev(1, "run.started", kind="code"), ev(2, "tool.finished", call_id="c", tool="pytest", ok=False), ev(3, "run.completed")])
    c = {x["run_id"]: x for x in rb.build([r1, r2, r3])["changes"]}
    assert c["r1"]["state"] == "terminado" and c["r1"]["verification"] == "sin_verificar"
    assert c["r2"]["verification"] == "verificado" and c["r3"]["verification"] == "fallo_verificacion"


def test_bloqueos_artefactos_y_proximo_paso_con_referencia():
    r = run("r1", [ev(1, "run.started", kind="code"), ev(2, "artifact.ready", artifact_id="a1", kind="doc", revision=3, path="/x/y.md"),
                   ev(3, "approval.required", approval_id="p", action="write /x")])
    b = rb.build([r])
    assert b["blockers"][0]["state"] == "esperando_aprobacion" and b["blockers"][0]["ref"] == "run:r1#3"
    assert b["artifacts"][0]["ref"] == "artifact:a1@3" and b["next_step"] == "resolver run:r1#3"


def test_desde_ultima_visita_y_obsolescencia():
    r = run("r1", [ev(1, "run.started", ts="2026-12-01T00:00:00Z", kind="x"), ev(2, "run.completed", ts="2026-12-01T00:01:00Z")])
    assert rb.build([r], last_visit="2026-12-02T00:00:00Z")["changes"] == []
    b = rb.build([r])
    assert not rb.is_stale(b, {"r1": 2}) and rb.is_stale(b, {"r1": 3}) and rb.is_stale(b, {"r1": 2, "r2": 1})


def test_decision_sin_referencia_no_se_lista_y_correccion_es_propuesta_sin_autoridad():
    b = rb.build([], decisions=[{"id": "d1", "text": "usar SQLite", "ref": "run:r1#2"}, {"id": "d2", "text": "inventada"}],
                 corrections=[{"text": "En realidad el despliegue es en Windows"}])
    assert [d["id"] for d in b["decisions"]] == ["d1"] and b["decisions_without_ref"] == ["d2"]
    assert b["memory_proposals"] == [{"kind": "memory_note_proposal", "text": "En realidad el despliegue es en Windows",
                                      "grants_authority": False}]


def test_markdown_sin_contenido_privado_por_defecto():
    r = run("r1", [ev(1, "run.started", kind="x"), ev(2, "artifact.ready", artifact_id="a1", kind="doc", revision=1,
                                                      title="Contrato secreto", path="/home/u/secreto.md"), ev(3, "run.completed")],
            title="Nómina de Pau")
    b = rb.build([r], decisions=[{"id": "d", "text": "despedir a Luis", "ref": "run:r1#3"}])
    md = rb.to_markdown(b)
    for privado in ("Nómina", "Contrato secreto", "secreto.md", "despedir"):
        assert privado not in md
    assert "run:r1#3" in md and "artifact:a1@1" in md
    pv = rb.to_markdown(b, include_private=True)
    assert "Nómina de Pau" in pv and "despedir a Luis" in pv
