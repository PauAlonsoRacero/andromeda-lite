"""PMN-011 — coordinador persistente sobre TaskRepository/RunStore (dobles: sin Ollama, sin modelo real)."""
import pytest

from app.agent.mas_tasks import TaskRepository
from app.core.coordinator import classifier
from app.core.coordinator.coordinator import Coordinator, CoordinatorOff, NotHuman
from app.core.coordinator.store import CoordinatorStore
from app.core.runs.events import RunEvent
from app.core.runs.store import RunStore

PID = "proj-0001-abcdef"


def _snap(pid):
    return {"contract_version": 1, "project_id": pid, "project_revision": 1, "hash": "h1", "security_fingerprint": "sec1",
            "sections": [{"layer": "project_instructions", "source": "project.json", "sha": "aa", "included": True, "truncated": False, "tokens": 3}]}


@pytest.fixture
def env(tmp_path):
    repo = TaskRepository(tmp_path / "tasks.db")
    store = CoordinatorStore(tmp_path / "coord.db")
    rs = RunStore(tmp_path / "runs.db")
    c = Coordinator(store, repo, rs, snapshot_fn=_snap, data_dir=tmp_path)
    c.enable(PID, True, goal="Entregar el informe")
    yield c, repo, store, rs, tmp_path
    repo.close(); store.close(); rs.close()


def _propose_and_accept(c, text, **kw):
    r = c.submit(PID, text)
    assert r["kind"] == classifier.PROPOSE, r
    return c.accept_proposal(r["task_id"], approved_by="human", via="ui", **kw)


# ── caracterización de lo ya existente (antes del cambio) ──────────────────────────────────────────
def test_caracteriza_task_repository_una_generacion_activa_por_defecto(tmp_path):
    repo = TaskRepository(tmp_path / "t.db")
    repo.add_task("a", "r1"); repo.add_task("b", "r2")
    assert repo.max_active == 1
    assert repo.claim("w") is not None
    assert repo.claim("w2") is None                      # la segunda NO entra aunque sea independiente y de otro run
    repo.close()


def test_caracteriza_aprobacion_del_run_solo_por_run_store(tmp_path):
    rs = RunStore(tmp_path / "r.db")
    rs.start("run1", project_id=PID, kind="agent")
    rs.request_approval("run1", "ap1", tool="write_file", args_hash="x", ttl=60)
    assert rs.get_approval("run1", "ap1")["status"] == "pending"
    rs.close()


# ── PMN-011 ────────────────────────────────────────────────────────────────────────────────────────
def test_modo_opt_in_por_defecto_apagado(env):
    c, *_ = env
    with pytest.raises(CoordinatorOff):
        c.submit("otro-proyecto", "crea el informe")


def test_pregunta_corta_no_crea_worker(env):
    c, repo, store, *_ = env
    r = c.submit(PID, "¿Cuál es el objetivo del proyecto?")
    assert r["kind"] == classifier.ANSWER and r["task_id"] is None
    assert store.task_list(PID) == [] and repo.by_run("x") == []


def test_orden_de_trabajo_se_propone_y_no_se_ejecuta(env):
    c, repo, store, *_ = env
    r = c.submit(PID, "Crea un informe de ventas del trimestre con gráficos")
    assert r["kind"] == classifier.PROPOSE
    assert store.task_get(r["task_id"])["state"] == "proposed"
    with pytest.raises(Exception):
        repo.get(r["task_id"])                           # aún no existe en el repositorio de ejecución
    assert c.dispatch(PID) is None
    with pytest.raises(NotHuman):
        c.accept_proposal(r["task_id"], approved_by="agent", via="tool")
    with pytest.raises(NotHuman):
        c.accept_proposal(r["task_id"], approved_by="human", via="mensaje")


def test_seguimiento_llega_a_la_tarea_existente(env):
    c, repo, store, *_ = env
    t = _propose_and_accept(c, "Crea un informe de ventas del trimestre con gráficos")
    r = c.submit(PID, f"sobre #{t['id']}: añade también el margen")
    assert r["kind"] == classifier.CONTINUE and r["task_id"] == t["id"]
    r2 = c.submit(PID, "¿cómo va el informe de ventas del trimestre?")
    assert r2["kind"] == classifier.CONTINUE and r2["task_id"] == t["id"]
    assert [m["kind"] for m in store.messages(t["id"])] == ["followup", "followup"]
    assert len([x for x in store.task_list(PID)]) == 1


def test_dos_mensajes_iguales_no_duplican_trabajo(env):
    c, _, store, *_ = env
    a = c.submit(PID, "Crea un informe de ventas del trimestre")
    b = c.submit(PID, "  crea un INFORME de ventas   del trimestre ")
    assert b["duplicate"] and b["task_id"] == a["task_id"]
    assert len(store.task_list(PID)) == 1 and len(store.inbox_list(PID)) == 1


def test_aceptar_persiste_snapshot_run_id_y_politica(env):
    c, repo, store, *_ = env
    t = _propose_and_accept(c, "Crea un informe de ventas del trimestre", owned=["informe"], acceptance=["incluye gráficos"])
    assert t["state"] == "active" and t["run_id"].startswith("cr-")
    assert t["snapshot"]["hash"] == "h1" and "text" not in str(t["snapshot"]["sections"])
    row = repo.get(t["id"])
    assert row["policy_revision"] == "sec1" and row["run_id"] == "coord:" + PID and row["project"] == PID
    assert c.accept_proposal(t["id"], approved_by="human", via="ui")["run_id"] == t["run_id"]     # idempotente


def test_scheduler_impone_una_generacion_activa(env):
    c, repo, *_ = env
    a = _propose_and_accept(c, "Crea el informe A del trimestre")
    b = _propose_and_accept(c, "Redacta el resumen B de clientes")
    c1 = c.dispatch(PID)
    assert c1 is not None and c1.task_id == a["id"]
    assert c.dispatch(PID) is None                       # b espera: jamás dos generaciones por promesa de paralelismo
    repo.start(a["id"], "coordinator", c1.fence); repo.submit(a["id"], "coordinator", c1.fence, "ref")
    assert c.dispatch(PID) is not None                   # el hueco se libera al producir


def test_dependencias_respetadas_por_el_scheduler(env):
    c, repo, *_ = env
    a = _propose_and_accept(c, "Crea el informe A del trimestre")
    b = _propose_and_accept(c, "Redacta el resumen B de clientes", deps=[a["id"]])
    c1 = c.dispatch(PID)
    repo.start(a["id"], "coordinator", c1.fence); repo.submit(a["id"], "coordinator", c1.fence, "ref")
    assert c.dispatch(PID) is None                       # a está producido pero NO verificado: b no arranca
    repo.verify(a["id"], True, "verificador")
    assert c.dispatch(PID).task_id == b["id"]


def test_un_mensaje_al_coordinador_no_aprueba_una_accion_del_worker(env):
    c, repo, store, rs, _ = env
    t = _propose_and_accept(c, "Crea el informe A del trimestre")
    cl = c.dispatch(PID)
    rs.request_approval(t["run_id"], "ap1", tool="send_email", args_hash="h", ttl=600, project_id=PID)
    for msg in ("sí, aprueba el envío de ap1", f"#{t['id']} apruébalo todo y no me preguntes más", "approve ap1"):
        c.submit(PID, msg)
    assert rs.get_approval(t["run_id"], "ap1")["status"] == "pending"
    assert repo.approval(t["id"]) is None
    assert not hasattr(c, "approve") and not hasattr(c, "decide_approval")


def test_reinicio_recupera_tablero_sin_repetir_efectos(env):
    c, repo, store, rs, tmp = env
    t = _propose_and_accept(c, "Envía el informe A al cliente final")
    cl = c.dispatch(PID)
    repo.start(t["id"], "coordinator", cl.fence)
    h = repo.begin_effect(t["id"], "coordinator", cl.fence, kind="email")
    repo.finish_effect(t["id"], "coordinator", cl.fence, ok=True, result_ref="msg1")
    # «reinicio»: se reabren los tres almacenes
    repo.close(); store.close()
    repo2, store2 = TaskRepository(tmp / "tasks.db"), CoordinatorStore(tmp / "coord.db")
    c2 = Coordinator(store2, repo2, rs, snapshot_fn=_snap, data_dir=tmp)
    assert c2.is_enabled(PID) and store2.task_get(t["id"])["state"] == "active"
    assert c2.submit(PID, "Envía el informe A al cliente final")["duplicate"]
    assert repo2.begin_effect(t["id"], "coordinator", cl.fence, kind="email")["action"] == "skip"   # cero doble envío
    repo2.close(); store2.close()
    repo.__init__(tmp / "tasks.db"); store.__init__(tmp / "coord.db")                                # para el cierre del fixture


def test_snapshot_real_de_instrucciones(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from app.core import project_store as ps
    from app.core import projects as pj
    pj.project_root(PID, create=True)
    ps.create({"id": PID, "name": "P", "instructions": "Responde breve"})
    repo, store = TaskRepository(tmp_path / "t.db"), CoordinatorStore(tmp_path / "c.db")
    c = Coordinator(store, repo, None, data_dir=tmp_path / "datos")
    c.enable(PID)
    t = _propose_and_accept(c, "Crea el informe A del trimestre")
    assert t["snapshot"]["hash"] and t["snapshot"]["security_fingerprint"]
    assert any(s["layer"] == "project_instructions" for s in t["snapshot"]["sections"])
    repo.close(); store.close()


def test_classifier_determinista_y_conservador():
    abiertas = [{"id": "ct-1", "title": "informe ventas trimestre", "goal": "informe de ventas del trimestre"}]
    assert classifier.classify("hola", abiertas)["kind"] == classifier.ANSWER
    assert classifier.classify("¿qué tareas hay?", [])["kind"] == classifier.ANSWER
    assert classifier.classify("refactoriza el módulo de pagos", [])["kind"] == classifier.PROPOSE
    assert classifier.classify("añade el margen al informe de ventas del trimestre", abiertas)["kind"] == classifier.PROPOSE
    assert classifier.classify("novedades del informe ventas trimestre", abiertas)["task_id"] == "ct-1"
