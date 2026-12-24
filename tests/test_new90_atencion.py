"""NEW-90 — bandeja de atención: un sitio con lo que espera decisión, sin filtrar otros proyectos ni contenido de incógnito; responder
se hace en el origen (aquí no se aprueba nada)."""
from types import SimpleNamespace

from app.core import attention as A

CONVS = [{"id": "c1", "title": "Informe", "project_id": "p1"}, {"id": "c2", "title": "Secreto otro", "project_id": "p2"},
         {"id": "c3", "title": "", "project_id": "p1", "extra": {"incognito": True}}]


def _job(jid, conv, status="waiting_approval", pend=1, task="Revisa el contrato", incog=False):
    return SimpleNamespace(id=jid, status=status, pending={f"a{i}": None for i in range(pend)},
                           meta={"conv": conv, "task": task, "incognito": incog}, created=100.0)


def test_reune_aprobaciones_del_agente_archivos_mcp_y_siguiente_paso():
    r = A.collect(jobs=[_job("j1", "c1"), _job("j0", "c1", status="running", pend=0)], convs=CONVS,
                  approvals=[{"kind": "file_action", "action": "write", "conv": "c1"}, {"kind": "mcp_call", "tool": "gh.issue", "conv": "c1"}],
                  next_steps=[{"id": "n1", "conv": "c1", "operation": {"tool": "read_file"}, "evidence": [{"file": "a.md"}]}])
    assert r["counts"] == {"agent_approval": 1, "file_action": 1, "mcp_call": 1, "next_step": 1}
    rutas = {i["kind"]: i["respond_at"] for i in r["items"]}
    assert rutas["agent_approval"] == "/api/agent/jobs/j1/approve" and rutas["mcp_call"] == "/api/files/actions/approve"
    assert r["items"][-1]["kind"] == "next_step"                    # lo que espera va antes que lo propuesto


def test_vista_de_proyecto_no_filtra_ni_cuenta_otros_proyectos():
    r = A.collect(jobs=[_job("j1", "c1"), _job("j2", "c2", task="Secreto otro")], convs=CONVS,
                  approvals=[{"kind": "file_action", "conv": "c2"}, {"kind": "file_action"}], project="p1")
    assert [i["id"] for i in r["items"]] == ["j1"] and r["total"] == 1
    assert "Secreto" not in str(r)


def test_incognito_sin_titulo_ni_conversacion():
    r = A.collect(jobs=[_job("j3", "c3", task="texto privado")], convs=CONVS)
    assert r["items"][0]["title"] == "" and r["items"][0]["conv"] is None and "privado" not in str(r)
    r2 = A.collect(jobs=[_job("j4", "c1", incog=True, task="otro privado")], convs=CONVS)
    assert "privado" not in str(r2)


def test_dos_trabajos_no_comparten_estado():
    r = A.collect(jobs=[_job("j1", "c1", pend=2), _job("j5", "c1", pend=1, task="Otra tarea")], convs=CONVS)
    assert {(i["id"], i["count"], i["title"]) for i in r["items"]} == {("j1", 2, "Revisa el contrato"), ("j5", 1, "Otra tarea")}


def test_ruta_http_solo_lectura(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        r = c.get("/api/attention", params={"project": "p1"})
        assert r.status_code == 200 and r.json()["project"] == "p1" and r.json()["total"] >= 0
        assert c.post("/api/attention").status_code == 405
