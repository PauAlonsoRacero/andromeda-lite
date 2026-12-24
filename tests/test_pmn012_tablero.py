"""PMN-012 — tablero derivado de TaskRepository + RunStore (dobles; sin modelo)."""
import pytest

from app.agent.mas_tasks import TaskRepository
from app.core.coordinator import board as bd
from app.core.coordinator.coordinator import Coordinator, CoordinatorError, NotHuman
from app.core.coordinator.store import CoordinatorStore
from app.core.runs.events import RunEvent
from app.core.runs.store import RunStore

PID, OTHER = "proj-0001-abcdef", "proj-0002-abcdef"


def _snap(pid):
    return {"hash": "h", "security_fingerprint": "s", "sections": []}


@pytest.fixture
def env(tmp_path):
    repo, store, rs = TaskRepository(tmp_path / "t.db"), CoordinatorStore(tmp_path / "c.db"), RunStore(tmp_path / "r.db")
    c = Coordinator(store, repo, rs, snapshot_fn=_snap, data_dir=tmp_path)
    for p in (PID, OTHER):
        c.enable(p)
    yield c, repo, rs
    repo.close(); store.close(); rs.close()


def _task(c, pid, text, **kw):
    r = c.submit(pid, text)
    return c.accept_proposal(r["task_id"], approved_by="human", via="ui", **kw)


def _ev(rs, run, seq, typ, **payload):
    rs.record(RunEvent(run, seq, typ, payload, None))


def test_caracteriza_runstore_un_evento_tardio_no_revive_un_run_terminal(env):
    c, repo, rs = env
    rs.start("r1", project_id=PID, kind="agent")
    _ev(rs, "r1", 1, "run.failed", code="internal")
    _ev(rs, "r1", 2, "tool.started", call_id="c", tool="x")
    assert rs.get("r1")["status"] == "failed"


def test_el_estado_sale_de_la_tarea_y_del_run_no_del_relato(env):
    c, repo, rs = env
    t = _task(c, PID, "Crea el informe A del trimestre")
    b = bd.build_board(c, PID)
    assert b["counts"]["queued"] == 1 and b["groups"]["queued"][0]["next_block"]["kind"] == "slot"
    cl = c.dispatch(PID)
    repo.start(t["id"], "coordinator", cl.fence)
    c.bind_job(t["id"], "job-1")
    rs.start("job-1", project_id=PID, kind="agent")
    assert bd.build_board(c, PID)["counts"]["working"] == 1
    _ev(rs, "job-1", 1, "run.failed", code="tool_error")             # el run falló aunque el modelo «diga» que va bien
    b = bd.build_board(c, PID)
    assert b["counts"]["failed"] == 1 and b["counts"]["working"] == 0 and b["counts"]["done"] == 0


def test_eof_sin_run_completed_no_aparece_terminado(env):
    c, repo, rs = env
    t = _task(c, PID, "Crea el informe A del trimestre")
    cl = c.dispatch(PID); repo.start(t["id"], "coordinator", cl.fence)
    c.bind_job(t["id"], "job-2"); rs.start("job-2", project_id=PID, kind="agent")
    rs.recover_after_restart()                                        # el stream se cortó: interrumpido, nunca completed
    card = bd.build_board(c, PID)["groups"]["partial"][0]
    assert card["status"] == "interrupted" and not card["integrated"] and card["group"] != "done"


def test_producido_verificado_aceptado_son_distintos(env):
    c, repo, rs = env
    t = _task(c, PID, "Crea el informe A del trimestre")
    cl = c.dispatch(PID); repo.start(t["id"], "coordinator", cl.fence); repo.submit(t["id"], "coordinator", cl.fence, "ref")
    card = bd.build_board(c, PID)["groups"]["ready_review"][0]
    assert (card["produced"], card["verified"], card["accepted"]) == (True, False, False) and card["next_block"]["kind"] == "verify_result"
    with pytest.raises(CoordinatorError):
        c.integrate(t["id"])
    c.verify_result(t["id"], True, "verificador")
    card = bd.build_board(c, PID)["groups"]["ready_review"][0]
    assert (card["verified"], card["accepted"]) == (True, False) and card["next_block"]["kind"] == "accept_result"
    with pytest.raises(NotHuman):
        c.accept_result(t["id"], approved_by="agent", via="tool")
    c.accept_result(t["id"], approved_by="human", via="ui")
    assert c.integrate(t["id"]) is True
    b = bd.build_board(c, PID)
    assert b["counts"]["done"] == 1 and b["groups"]["done"][0]["accepted"] and b["waiting_for_you"] == []


def test_esperando_por_ti_abre_la_aprobacion_correcta(env):
    c, repo, rs = env
    t = _task(c, PID, "Envía el informe A al cliente final")
    cl = c.dispatch(PID); repo.start(t["id"], "coordinator", cl.fence)
    c.bind_job(t["id"], "job-3"); rs.start("job-3", project_id=PID, kind="agent")
    rs.request_approval("job-3", "ap-9", tool="send_email", args_hash="h", ttl=600, project_id=PID)
    b = bd.build_board(c, PID)
    assert b["counts"]["waiting"] == 1
    w = b["waiting_for_you"][0]
    assert w["kind"] == "approval" and w["action"] == {"type": "open_approval", "run_id": "job-3", "approval_id": "ap-9", "tool": "send_email"}
    n = bd.grouped_notification(b)
    assert n["waiting"] == 1 and n["approves_anything"] is False and "informe" not in str(n)


def test_propuestas_aparecen_en_pendientes_y_esperando(env):
    c, *_ = env
    r = c.submit(PID, "Crea el informe A del trimestre")
    b = bd.build_board(c, PID)
    assert b["counts"]["pending"] == 1 and b["waiting_for_you"][0]["kind"] == "accept_proposal"
    assert b["waiting_for_you"][0]["action"]["task_id"] == r["task_id"]


def test_unknown_va_a_parcial_con_efectos_a_reconciliar(env):
    c, repo, rs = env
    t = _task(c, PID, "Envía el informe A al cliente final")
    cl = c.dispatch(PID); repo.start(t["id"], "coordinator", cl.fence)
    repo.begin_effect(t["id"], "coordinator", cl.fence, kind="email")
    repo._now = lambda: 9e12                                          # el lease vence
    repo.expire_leases()
    card = bd.build_board(c, PID)["groups"]["partial"][0]
    assert card["next_block"]["kind"] == "reconcile" and card["next_block"]["action"]["uncertain_effects"]


def test_cuentas_coinciden_con_los_runs_y_no_cruzan_proyectos(env):
    c, repo, rs = env
    a = _task(c, PID, "Crea el informe A del trimestre")
    b_ = _task(c, OTHER, "Crea el informe B del trimestre")
    c.repo.max_active = 2
    for t in (a, b_):
        cl = c.dispatch(t["project_id"]); repo.start(t["id"], "coordinator", cl.fence)
        c.bind_job(t["id"], "job-" + t["id"]); rs.start("job-" + t["id"], project_id=t["project_id"], kind="agent")
    rs.request_approval("job-" + b_["id"], "apx", tool="send_email", args_hash="h", ttl=600, project_id=OTHER)
    ba, bb = bd.build_board(c, PID), bd.build_board(c, OTHER)
    assert ba["total"] == 1 and ba["runs"]["total"] == 1 and ba["waiting_for_you"] == []
    assert bb["total"] == 1 and bb["counts"]["waiting"] == 1
    assert sum(ba["counts"].values()) == ba["total"]
    assert "job-" + a["id"] not in str(bb)


def test_coste_medido_o_desconocido(env):
    c, repo, rs = env
    t = _task(c, PID, "Crea el informe A del trimestre")
    cl = c.dispatch(PID); repo.start(t["id"], "coordinator", cl.fence)
    c.bind_job(t["id"], "job-4"); rs.start("job-4", project_id=PID, kind="agent")
    assert bd.build_board(c, PID)["groups"]["working"][0]["cost"] == {"known": False}
    _ev(rs, "job-4", 1, "usage.updated", prompt_tokens=120, completion_tokens=30)
    assert bd.build_board(c, PID)["groups"]["working"][0]["cost"] == {"known": True, "prompt_tokens": 120, "completion_tokens": 30}


def test_expandir_por_paso(env):
    c, repo, rs = env
    t = _task(c, PID, "Crea el informe A del trimestre")
    cl = c.dispatch(PID); repo.start(t["id"], "coordinator", cl.fence)
    card = bd.build_board(c, PID, expand=True)["groups"]["working"][0]
    assert [s["kind"] for s in card["steps"]] == ["claim", "start"]
