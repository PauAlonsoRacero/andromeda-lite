"""PMN-015 — continuidad local honesta (dobles; sin inhibidor de sueño real: solo contrato/estado)."""
import asyncio
from datetime import datetime, timedelta

import pytest

from app.agent.mas_tasks import EffectUncertain, TaskRepository
from app.core import schedules
from app.core.coordinator import board as bd
from app.core.coordinator import continuity as ct
from app.core.coordinator.coordinator import Coordinator, CoordinatorError, NotHuman
from app.core.coordinator.store import CoordinatorStore
from app.core.runs.store import RunStore

PID = "proj-0001-abcdef"
T0 = datetime(2026, 12, 5, 22, 0, 0)


@pytest.fixture
def env(tmp_path):
    repo, store, rs = TaskRepository(tmp_path / "t.db"), CoordinatorStore(tmp_path / "c.db"), RunStore(tmp_path / "r.db")
    c = Coordinator(store, repo, rs, snapshot_fn=lambda p: {"hash": "h", "security_fingerprint": "s", "sections": []}, data_dir=tmp_path)
    c.enable(PID)
    yield c, repo, rs, tmp_path
    repo.close(); store.close(); rs.close()


def _task(c, text="Envía el informe A al cliente final", **kw):
    r = c.submit(PID, text)
    return c.accept_proposal(r["task_id"], approved_by="human", via="ui", **kw)


# ── caracterización de lo existente ────────────────────────────────────────────────────────────────
def test_caracteriza_runstore_reinicio_nunca_completa_y_scheduler_no_hace_rafaga(tmp_path):
    rs = RunStore(tmp_path / "r.db")
    rs.start("r1", project_id=PID, kind="agent")
    assert rs.recover_after_restart() == 1 and rs.get("r1")["status"] == "interrupted"
    rs.close()
    st = schedules.ScheduleStore(tmp_path / "s.db")
    t = st.create({"title": "t", "prompt": "p", "kind": "interval", "every_min": 15, "missed": "skip"}, T0)
    ejecuciones = []

    async def runner(task):
        ejecuciones.append(task["id"])
        return "ok"
    sc = schedules.Scheduler(st, runner, clock=lambda: T0 + timedelta(hours=10))
    asyncio.run(sc.tick())                                                        # 10 h después (≈40 ticks perdidos)
    assert len(ejecuciones) == 1                                                  # UNA vez, no 40


def test_caracteriza_efecto_unknown_no_se_repite(env):
    c, repo, rs, _ = env
    t = _task(c)
    cl = c.dispatch(PID); repo.start(t["id"], "coordinator", cl.fence)
    repo.begin_effect(t["id"], "coordinator", cl.fence, kind="email")
    repo.mark_effect_unknown(t["id"], "coordinator", cl.fence)
    with pytest.raises(EffectUncertain):
        repo.begin_effect(t["id"], "coordinator", cl.fence, kind="email")


# ── PMN-015 ────────────────────────────────────────────────────────────────────────────────────────
def test_suspender_persiste_checkpoint_y_frena_el_despacho(env):
    c, repo, rs, _ = env
    a = _task(c, "Crea el informe A del trimestre")
    out = ct.suspend(c, "suspend")
    assert out["checkpoint"]["tasks"][0]["status"] == "pending" and out["checkpoint"]["tasks"][0]["eligible_at"] is not None
    assert out["pending"][0]["task_id"] == a["id"] and "pausa" in out["note"]
    assert c.dispatch(PID) is None                                                # suspendido: no se despacha
    assert c.store.kv_get("checkpoint")["tasks"][0]["id"] == a["id"]
    assert bd.build_board(c, PID)["continuity"]["suspended"]["reason"] == "suspend"


def test_reanudar_no_relanza_unknown_ni_duplica_envios(env):
    c, repo, rs, _ = env
    sent, unk = _task(c, "Envía el informe A al cliente final"), None
    cl = c.dispatch(PID); repo.start(sent["id"], "coordinator", cl.fence)
    c.bind_job(sent["id"], "job-1"); rs.start("job-1", project_id=PID, kind="agent")
    repo.begin_effect(sent["id"], "coordinator", cl.fence, kind="email")
    repo.finish_effect(sent["id"], "coordinator", cl.fence, ok=True, result_ref="m1")        # el envío se confirmó
    ct.suspend(c, "suspend")
    repo._now = lambda: 9e12                                                      # tras la suspensión el lease venció
    r = ct.resume(c)
    assert r["resumed"] and r["relaunched"] == [] and r["runs_interrupted"] == 1 and rs.get("job-1")["status"] == "interrupted"
    assert r["needs_reconcile"][0]["task_id"] == sent["id"]
    assert c.dispatch(PID) is None                                                # unknown NO vuelve a la cola
    assert repo.get(sent["id"])["status"] == "unknown"
    again = ct.resume(c)                                                          # idempotente
    assert again["resumed"] is False and again["already"]
    with pytest.raises(NotHuman):
        ct.reconcile_task(c, sent["id"], "produced", approved_by="agent", via="tool", result_ref="x")
    assert ct.reconcile_task(c, sent["id"], "produced", approved_by="human", via="ui", result_ref="m1") == "produced"


def test_reanudar_con_efecto_incierto_obliga_a_reconciliar_antes_de_reabrir(env):
    c, repo, rs, _ = env
    t = _task(c)
    cl = c.dispatch(PID); repo.start(t["id"], "coordinator", cl.fence)
    repo.begin_effect(t["id"], "coordinator", cl.fence, kind="email")             # intención sin cerrar
    ct.suspend(c, "app_exit"); repo._now = lambda: 9e12
    r = ct.resume(c)
    assert r["needs_reconcile"][0]["uncertain_effects"]
    with pytest.raises(Exception):
        ct.reconcile_task(c, t["id"], "not_started", approved_by="human", via="ui")   # efectos inciertos: no se reabre a ciegas


def test_cerrar_la_app_muestra_pendientes_sin_fingir_ejecucion(env):
    c, repo, rs, _ = env
    c.submit(PID, "Crea el informe A del trimestre")                                # propuesta sin aceptar
    b = _task(c, "Redacta el anexo B de clientes")
    pend = ct.pending_on_close(c)
    assert {x["status"] for x in pend} == {"proposed", "pending"} and all(x["status"] != "completed" for x in pend)


def test_programacion_opt_in_y_politica_de_perdidos_sin_rafaga(env, tmp_path):
    c, repo, rs, _ = env
    st = schedules.ScheduleStore(tmp_path / "s.db")
    t = st.create({"title": "Resumen diario", "prompt": "resume", "kind": "interval", "every_min": 15, "missed": "run_once"}, T0)
    with pytest.raises(NotHuman):
        ct.enable_schedule(c, PID, t["id"], approved_by="agent", via="tool")
    with pytest.raises(CoordinatorError):
        ct.enable_schedule(c, "otro", t["id"], approved_by="human", via="ui")      # proyecto sin modo coordinador
    ct.enable_schedule(c, PID, t["id"], policy="propose", approved_by="human", via="ui")
    ahora = T0 + timedelta(hours=10)                                              # «una noche»
    assert ct.missed_count(st.get(t["id"]), ahora) >= 40
    out = ct.catchup(c, st, ahora)
    assert len(out) == 1 and out[0]["action"] == "proposed" and out[0]["missed"] >= 40
    props = [x for x in c.store.task_list(PID) if x["state"] == "proposed"]
    assert len(props) == 1                                                        # UNA propuesta, no decenas de trabajos
    nuevo = datetime.fromisoformat(st.get(t["id"])["next_run"])
    assert nuevo > ahora                                                          # nada se ejecutó: el siguiente tick es futuro
    assert ct.catchup(c, st, ahora) == []                                         # idempotente: nada más que hacer
    asyncio.run(schedules.Scheduler(st, _nunca, clock=lambda: ahora).tick())     # y el scheduler no dispara los perdidos


async def _nunca(task):
    raise AssertionError("no se ejecuta lo perdido")


def test_politica_skip_salta_sin_crear_nada(env, tmp_path):
    c, *_ = env
    st = schedules.ScheduleStore(tmp_path / "s.db")
    t = st.create({"title": "T", "prompt": "p", "kind": "interval", "every_min": 30}, T0)
    ct.enable_schedule(c, PID, t["id"], policy="skip", approved_by="human", via="ui")
    out = ct.catchup(c, st, T0 + timedelta(hours=8))
    assert out[0]["action"] == "skipped" and out[0]["task_id"] is None and c.store.task_list(PID) == []


def test_before_realign_cuenta_lo_perdido_antes_de_que_realign_lo_mueva(env, tmp_path):
    c, *_ = env
    st = schedules.ScheduleStore(tmp_path / "s.db")
    t = st.create({"title": "T", "prompt": "p", "kind": "interval", "every_min": 30}, T0)
    ct.enable_schedule(c, PID, t["id"], policy="propose", approved_by="human", via="ui")
    ahora = T0 + timedelta(hours=8)
    vistos = []
    sc = schedules.Scheduler(st, _nunca, clock=lambda: ahora, before_realign=lambda s, now: vistos.extend(ct.catchup(c, s, now)))

    async def un_vuelta():
        task = asyncio.create_task(sc.loop(tick_s=0.01))
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    asyncio.run(un_vuelta())
    assert len(vistos) == 1 and vistos[0]["missed"] >= 15


class Inhibidor:
    def __init__(self, falla=False):
        self.activo, self.acquires, self.releases, self.falla = False, 0, 0, falla

    def acquire(self):
        if self.falla:
            raise OSError("sin backend")
        self.activo, self.acquires = True, self.acquires + 1

    def release(self):
        self.activo, self.releases = False, self.releases + 1


def test_equipo_despierto_contrato_y_liberacion_siempre(env):
    c, repo, rs, _ = env
    t = _task(c)
    inh = Inhibidor()
    with pytest.raises(NotHuman):
        ct.request_keep_awake(c, t["id"], approved_by="agent", via="tool", backend=inh)
    cl = c.dispatch(PID); repo.start(t["id"], "coordinator", cl.fence)
    s = ct.request_keep_awake(c, t["id"], approved_by="human", via="ui", backend=inh)
    assert s["requested"] and s["active"] and s["visible_toggle"] and inh.activo
    assert ct.sync_keep_awake(c, backend=inh) is False and inh.activo             # sigue trabajando: se mantiene
    repo.submit(t["id"], "coordinator", cl.fence, "ref")                          # termina su trabajo
    assert ct.sync_keep_awake(c, backend=inh) is True
    assert not inh.activo and inh.releases == 1 and not ct.keep_awake_state(c)["requested"]
    # al suspender / salir también se libera el estado
    t2 = _task(c, "Crea el informe B del trimestre")
    cl2 = c.dispatch(PID); repo.start(t2["id"], "coordinator", cl2.fence)
    ct.request_keep_awake(c, t2["id"], approved_by="human", via="ui", backend=inh)
    assert inh.activo
    ct.suspend(c, "app_exit", backend=inh)
    assert not ct.keep_awake_state(c)["requested"] and not inh.activo
    # sin backend nativo el estado lo dice con honestidad
    ct.resume(c)
    s3 = ct.request_keep_awake(c, t2["id"], approved_by="human", via="ui", backend=Inhibidor(falla=True))
    assert s3["requested"] and s3["active"] is False
    cl2b = repo.get(t2["id"])
    repo.cancel(t2["id"])
    assert ct.sync_keep_awake(c) is True and not ct.keep_awake_state(c)["requested"]
