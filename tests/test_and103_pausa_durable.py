"""AND-103: pausa durable por aprobación y reanudación (RunStore + Job.approver + JobManager)."""
import asyncio
from types import SimpleNamespace

from app.agent.jobs import Job, JobManager
from app.agent.mas_tasks import approval_args_hash, approval_effect_key
from app.core.runs.store import RunStore

ARGS = {"path": "a.txt", "content": "hola"}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _store(tmp_path, clock=None):
    return RunStore(tmp_path / "runs.db", clock=clock or Clock())


def _req(args=ARGS, tool="write_file"):
    return SimpleNamespace(id="ap1", tool=tool, args=args, preview="p", reason="r", fingerprint="fp", extra={})


def _pedir(s, args=ARGS, ttl=100):
    return s.request_approval("r1", "ap1", tool="write_file", args_hash=approval_args_hash("write_file", args), ttl=ttl,
                              decision_path="/jobs/r1/approve", payload={"args": args})


def test_solicitud_sobrevive_al_reinicio(tmp_path):
    s = _store(tmp_path)
    _pedir(s)
    assert s.get("r1")["status"] == "waiting_approval"
    s.close()
    s2 = _store(tmp_path)
    assert s2.recover_after_restart() == 0                    # NO se interrumpe: hay solicitud vigente
    run = s2.get("r1")
    assert run["status"] == "waiting_approval"
    p = s2.pending_approvals("r1")
    assert len(p) == 1 and p[0]["tool"] == "write_file" and p[0]["payload"]["args"] == ARGS and p[0]["decision_path"]
    assert s2.last_checkpoint("r1")["approval_wait"]["approval_id"] == "ap1"
    s2.close()


def test_aprobar_tras_reinicio_y_reanudar_mismo_payload(tmp_path):
    s = _store(tmp_path)
    _pedir(s)
    s.close()
    s2 = _store(tmp_path)
    s2.recover_after_restart()
    assert s2.decide_approval("r1", "ap1", True)["state"] == "approved"
    rs = s2.resume_state("r1")
    assert rs["approved"][0]["payload"]["args"] == ARGS and rs["checkpoint"]["approval_wait"]["args_hash"] == approval_args_hash("write_file", ARGS)
    assert s2.claim_approved("r1", "ap1", approval_args_hash("write_file", ARGS))["ok"]
    assert s2.get("r1")["status"] == "running"
    s2.close()


def test_aprobacion_duplicada_se_ejecuta_una_vez(tmp_path):
    s = _store(tmp_path)
    _pedir(s)
    h = approval_args_hash("write_file", ARGS)
    assert s.decide_approval("r1", "ap1", True)["state"] == "approved"
    assert s.decide_approval("r1", "ap1", True)["state"] == "duplicate"
    assert s.decide_approval("r1", "ap1", False)["allow"] is True          # la primera decisión gana
    assert s.claim_approved("r1", "ap1", h)["ok"]
    assert s.claim_approved("r1", "ap1", h) == {"ok": False, "reason": "consumed", "approval": None}
    s.close()


def test_cambiar_argumentos_invalida(tmp_path):
    s = _store(tmp_path)
    _pedir(s)
    otro = approval_args_hash("write_file", {**ARGS, "path": "b.txt"})
    s.decide_approval("r1", "ap1", True)
    assert s.claim_approved("r1", "ap1", otro)["reason"] == "mismatch"      # otra acción: no vale
    assert s.claim_approved("r1", "ap1", approval_args_hash("write_file", ARGS))["ok"]   # la suya sigue valiendo (una vez)
    (tmp_path / "x").mkdir()
    s2 = _store(tmp_path / "x")
    _pedir(s2)
    assert s2.decide_approval("r1", "ap1", True, args_hash=otro)["state"] == "mismatch"
    assert s2.get("r1")["status"] == "failed" and s2.get("r1")["error"] == "approval_invalid"
    s.close()
    s2.close()


def test_caducidad_cierra_el_run_con_estado_explicito(tmp_path):
    ck = Clock()
    s = _store(tmp_path, ck)
    _pedir(s, ttl=60)
    ck.t += 61
    assert s.decide_approval("r1", "ap1", True)["state"] == "expired"
    run = s.get("r1")
    assert run["status"] == "failed" and run["error"] == "approval_expired"
    assert s.events("r1")[-1]["type"] == "run.failed"
    s.close()


def test_caducidad_en_el_arranque(tmp_path):
    ck = Clock()
    s = _store(tmp_path, ck)
    _pedir(s, ttl=60)
    s.close()
    ck.t += 3600
    s2 = _store(tmp_path, ck)
    s2.recover_after_restart()
    assert s2.get("r1")["error"] == "approval_expired" and s2.pending_approvals("r1") == []
    s2.close()


def test_rechazo_tras_reinicio_cierra_run(tmp_path):
    s = _store(tmp_path)
    _pedir(s)
    r = s.decide_approval("r1", "ap1", False, close_on_deny=True)
    assert r["state"] == "denied"
    assert s.get("r1")["status"] == "cancelled" and s.get("r1")["error"] == "approval_denied"
    s.close()


def test_repetir_la_misma_solicitud_es_idempotente_y_la_consumida_exige_nueva(tmp_path):
    s = _store(tmp_path)
    a = _pedir(s)
    b = _pedir(s)
    assert a["nonce"] == b["nonce"]
    s.decide_approval("r1", "ap1", True)
    s.claim_approved("r1", "ap1", approval_args_hash("write_file", ARGS))
    c = _pedir(s)
    assert c["status"] == "pending" and c["nonce"] != a["nonce"]           # aprobación vieja no vale para repetir
    s.close()


def test_incognito_no_persiste(tmp_path):
    s = _store(tmp_path)
    assert s.request_approval("r1", "ap1", tool="t", args_hash="h", ttl=5, incognito=True) is None
    assert s.get("r1") is None
    s.close()


def test_clave_de_efecto_estable():
    assert approval_effect_key("r1", "ap1", "write_file", ARGS) == approval_effect_key("r1", "ap1", "write_file", dict(ARGS))
    assert approval_effect_key("r1", "ap1", "write_file", ARGS) != approval_effect_key("r1", "ap1", "write_file", {**ARGS, "content": "x"})


def test_job_approver_persiste_y_aprobar_en_vivo_consume(tmp_path):
    async def go():
        s = _store(tmp_path)
        jm = JobManager()
        jm.attach_store(s)
        job = Job(id="r1", durable=s)
        jm._jobs["r1"] = job
        t = asyncio.create_task(job.approver(_req()))
        await asyncio.sleep(0.05)
        assert s.get_approval("r1", "ap1")["status"] == "pending" and job.status == "waiting_approval"
        res = jm.approve_ex("r1", "ap1", True)
        assert res["state"] == "approved"
        assert await t is True
        assert s.get_approval("r1", "ap1")["status"] == "consumed"
        assert jm.approve_ex("r1", "ap1", True)["state"] == "duplicate"    # doble clic: no vuelve a ejecutar
        s.close()
    asyncio.run(go())


def test_job_rechazo_en_vivo_no_deja_pendientes(tmp_path):
    async def go():
        s = _store(tmp_path)
        jm = JobManager()
        jm.attach_store(s)
        job = Job(id="r1", durable=s)
        jm._jobs["r1"] = job
        t = asyncio.create_task(job.approver(_req()))
        await asyncio.sleep(0.05)
        jm.approve_ex("r1", "ap1", False, note="no")
        assert await t is False and job.pending == {}
        assert s.get_approval("r1", "ap1")["status"] == "denied" and s.pending_approvals("r1") == []
        s.close()
    asyncio.run(go())


def test_reanudar_job_con_mismo_id_consume_aprobacion_previa(tmp_path):
    s = _store(tmp_path)
    _pedir(s)
    s.decide_approval("r1", "ap1", True)                       # decidida mientras no había trabajo vivo
    async def go():
        jm = JobManager()
        jm.attach_store(s)
        async def factory(job):
            ok = await job.approver(_req())
            return SimpleNamespace(text=str(ok), rounds=1, hit_limit=False, cancelled=False)
        job = jm.start(factory, job_id="r1")
        await job.task
        assert job.result["text"] == "True" and s.get_approval("r1", "ap1")["status"] == "consumed"
    asyncio.run(go())
    s.close()


def test_job_con_args_distintos_no_reutiliza_aprobacion(tmp_path):
    s = _store(tmp_path)
    _pedir(s)
    s.decide_approval("r1", "ap1", True)
    async def go():
        job = Job(id="r1", durable=s)
        t = asyncio.create_task(job.approver(_req({**ARGS, "path": "otro"})))
        await asyncio.sleep(0.05)
        assert not t.done() and s.get_approval("r1", "ap1")["status"] == "pending"   # pide de nuevo
        job.cancel.set()
        for f in job.pending.values():
            f.set_result(False)
        assert await t is False
    asyncio.run(go())
    s.close()


def test_sin_store_se_comporta_como_antes():
    async def go():
        jm = JobManager()
        job = Job(id="j")
        jm._jobs["j"] = job
        t = asyncio.create_task(job.approver(_req()))
        await asyncio.sleep(0.02)
        assert jm.approve("j", "ap1", True) and await t is True
        assert jm.approve("j", "ap1", True) is False
    asyncio.run(go())


def test_ruta_get_approvals_lista_las_pendientes(tmp_path):
    """GET /api/agent/jobs/{id}/approvals devuelve las solicitudes pendientes persistidas (sin ellas, lista vacía)."""
    from fastapi.testclient import TestClient

    from app import create_app
    app = create_app()
    with TestClient(app) as c:
        app.state.run_store = RunStore(tmp_path / "runs.db")
        app.state.run_store.start("rap", project_id=None, kind="agent")
        app.state.run_store.request_approval("rap", "ap-x", tool="run_command", args_hash="h1", ttl=300, decision_path="user")
        h = {"Authorization": f"Bearer {app.state.session_token}"}
        r = c.get("/api/agent/jobs/rap/approvals", headers=h)
        assert r.status_code == 200 and [a["tool"] for a in r.json()["approvals"]] == ["run_command"]
        assert c.get("/api/agent/jobs/otro/approvals", headers=h).json() == {"approvals": []}
