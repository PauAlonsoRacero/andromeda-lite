"""Fase 11.6 · vista «Proyecto»: una fila por chat, aislada, sin incógnito, solo con ≥2 chats."""
from _i18n import i18n_text  # VIS-11: textos en frontend/src/i18n/<idioma>.js
from app.agent.project_runs import project_runs, summarize


def ev(seq, type_, payload=None, ts=None):
    return {"seq": seq, "ts": ts or float(seq), "type": type_, "payload": payload or {}, "run_id": "r"}


def todo(*estados):
    return ev(1, "todo_update", {"steps": [{"title": f"paso {i}", "status": s} for i, s in enumerate(estados, 1)]})


def test_resumen_de_un_chat_en_curso():
    r = summarize([todo("done", "in_progress", "pending"), ev(2, "state_change", {"state": "started"}),
                   ev(3, "output_created", {"name": "a.md"})])
    assert r["status"] == "running" and r["step_idx"] == 2 and r["step_total"] == 3 and r["steps_done"] == 1
    assert r["current_step_title"] == "paso 2" and r["outputs_count"] == 1 and r["updated_at"] == 3.0


def test_estados_terminales_y_vivos():
    assert summarize([ev(1, "state_change", {"state": "done"})])["status"] == "done"
    assert summarize([ev(1, "state_change", {"state": "error"})])["status"] == "error"
    assert summarize([ev(1, "state_change", {"state": "cancelled"})])["status"] == "idle"
    assert summarize([])["status"] == "idle" and summarize([])["updated_at"] is None
    assert summarize([ev(1, "state_change", {"state": "started"})], live="waiting_approval")["status"] == "needs_approval"
    assert summarize([ev(1, "state_change", {"state": "done"})], queued=True)["status"] == "queued"
    assert summarize([ev(1, "state_change", {"state": "started"})], queued=True)["status"] == "running"      # lo que corre no está en cola


CONVS = [{"id": "a", "title": "A", "project_id": "p"}, {"id": "b", "title": "B", "project_id": "p"},
         {"id": "c", "title": "C", "project_id": "p"}, {"id": "d", "title": "D", "project_id": "p", "incognito": True},
         {"id": "x", "title": "X", "project_id": "otro"}, {"id": "y", "title": "Y", "project_id": None}]
EVS = {"a": [ev(1, "state_change", {"state": "started"})], "b": [ev(1, "state_change", {"state": "started"})],
       "c": [ev(1, "state_change", {"state": "done"}, ts=50.0)], "d": [ev(1, "state_change", {"state": "started"})],
       "x": [ev(1, "state_change", {"state": "started"})]}


def test_grupos_en_orden_y_aprobar_baja_la_fila_sin_recargar():
    r = project_runs("p", CONVS, lambda c: EVS.get(c, []), lambda c: "waiting_approval" if c == "b" else None)
    assert [x["conversation_id"] for x in r["runs"]] == ["b", "a", "c"]
    assert [x["status"] for x in r["runs"]] == ["needs_approval", "running", "done"] and r["totals"]["needs_approval"] == 1
    r2 = project_runs("p", CONVS, lambda c: EVS.get(c, []), lambda c: None)                        # tras aprobar: vuelve a su sitio
    assert [x["status"] for x in r2["runs"]].count("needs_approval") == 0


def test_incognito_y_otros_proyectos_no_aparecen_y_se_aisla_cada_chat():
    pedidos = []

    def eventos(cid):
        pedidos.append(cid)
        return EVS.get(cid, [])
    r = project_runs("p", CONVS, eventos)
    ids = {x["conversation_id"] for x in r["runs"]}
    assert ids == {"a", "b", "c"} and "d" not in ids and "x" not in ids
    assert "d" not in pedidos and "x" not in pedidos                                               # ni siquiera se leen sus eventos


def test_con_menos_de_dos_chats_no_hay_vista():
    r = project_runs("p", [CONVS[0], CONVS[3]], lambda c: EVS.get(c, []))                          # uno normal + uno incógnito
    assert r["available"] is False and r["runs"] == []


def test_ruta_http(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        r = c.get("/api/projects/p-nuevo/runs")
        assert r.status_code == 200 and r.json()["available"] is False
        assert c.get("/api/projects/" + "x" * 200 + "/runs").status_code == 422


def test_ui_y_textos_en_seis_idiomas():
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    comp = (root / "frontend/src/components/ProjectRuns.jsx").read_text()
    assert "/api/projects/" in comp and "/runs" in comp and "data()?.available" in comp          # solo lectura y solo con la vista disponible
    assert "ProjectRuns" in (root / "frontend/src/components/SidePanel.jsx").read_text()
    i18n = i18n_text()
    for k in ("side.project_view", "side.project_note", "side.pg_needs_approval", "side.pg_running", "side.pg_queued",
              "side.pg_error", "side.pg_done", "side.pg_idle"):
        assert len(re.findall(r"'%s':" % re.escape(k), i18n)) == 6, k
