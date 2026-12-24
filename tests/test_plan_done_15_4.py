"""15.4 — plan con criterio de «hecho»: apagado por defecto; paso sin evidencia se reabre; planes antiguos intactos; línea base medible."""
from app.agent.plan import PlanStore, reopen_without_evidence, validate_items, register_plan_tools
from app.agent.tools import ToolContext, ToolRegistry
from app.core.workspace import Workspace
from app.eventlog.health import aggregate


def _tool(tmp_path):
    reg = ToolRegistry(); register_plan_tools(reg)
    store = PlanStore(None)
    ctx = ToolContext(Workspace(root=tmp_path, versions=False)); ctx.extra["plan_store"] = store; ctx.extra["conv_id"] = "c"
    return reg.get("update_plan"), ctx, store


def test_campos_opcionales_y_alias_en_castellano():
    it = validate_items([{"text": "a", "hecho_cuando": "existe x.py", "evidencia": "x.py creado"}, "b"])
    assert it[0]["done_when"] == "existe x.py" and it[0]["evidence"] == "x.py creado" and "done_when" not in it[1]


def test_sin_evidencia_se_reabre_con_evidencia_se_cierra():
    prev = [{"text": "a", "status": "in_progress"}]
    out, av = reopen_without_evidence(prev, [{"text": "a", "status": "done", "done_when": "test pasa"}])
    assert out[0]["status"] == "in_progress" and len(av) == 1
    out, av = reopen_without_evidence(prev, [{"text": "a", "status": "done", "done_when": "test pasa", "evidence": "pytest: 3 passed"}])
    assert out[0]["status"] == "done" and not av


def test_planes_antiguos_y_pasos_ya_cerrados_no_se_tocan():
    out, av = reopen_without_evidence([{"text": "a", "status": "done"}], [{"text": "a", "status": "done", "done_when": "x"}, {"text": "b", "status": "done"}])
    assert [i["status"] for i in out] == ["done", "done"] and not av


def test_si_ya_hay_uno_en_curso_el_reabierto_pasa_a_pending():
    out, _ = reopen_without_evidence([], [{"text": "a", "status": "done", "done_when": "x"}, {"text": "b", "status": "in_progress"}])
    assert out[0]["status"] == "pending"


def test_la_herramienta_no_cambia_nada_si_esta_apagado(tmp_path, monkeypatch):
    monkeypatch.delenv("ANDROMEDA_PLAN_DONE", raising=False)
    t, ctx, store = _tool(tmp_path)
    t.handler(ctx, {"items": [{"text": "a", "status": "done", "done_when": "x"}]})
    assert store.get("c")[0]["status"] == "done"


def test_la_herramienta_reabre_si_esta_encendido(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_PLAN_DONE", "1")
    t, ctx, store = _tool(tmp_path)
    msg = t.handler(ctx, {"items": [{"text": "a", "status": "done", "done_when": "x"}]})
    assert store.get("c")[0]["status"] == "in_progress" and "evidence" in msg
    assert "hecho cuando: x" in store.render("c")


def test_linea_base_en_el_panel_de_salud():
    ev = lambda steps, run="r": {"type": "todo_update", "run_id": run, "payload": {"steps": steps}}      # noqa: E731
    a = aggregate([ev([{"text": "a", "status": "done", "evidence": False}, {"text": "b", "status": "done", "evidence": True}]),
                   ev([{"text": "a", "status": "done", "evidence": False}])])
    assert a["plan_done_steps"] == 2 and a["plan_done_without_evidence"] == 1
