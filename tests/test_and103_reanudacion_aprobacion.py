"""AND-103: reanudar tras reiniciar al aprobar (resume_approval + RunStore + JobManager)."""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.agent import resume_approval as rap
from app.agent.jobs import JobJournal, JobManager
from app.agent.mas_tasks import approval_args_hash
from app.core.runs.store import RunStore

ARGS = {"path": "a.txt", "content": "hola"}
BODY = {"messages": [{"role": "user", "content": "crea a.txt"}], "model": "m1", "mode": "act", "conv_id": "c1"}


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def _req(store, models=("m1",)):
    reg = SimpleNamespace(available_models=list(models)) if models is not None else None
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(run_store=store, registry=reg)))


def _pausado(tmp_path, ck, spec=True, ttl=100):
    """Run con solicitud pendiente y spec guardado; luego «reinicio» (cierra y reabre el almacén)."""
    s = RunStore(tmp_path / "runs.db", clock=ck)
    if spec:
        assert rap.remember(s, "r1", BODY, incognito=False)
    s.request_approval("r1", "ap1", tool="write_file", args_hash=approval_args_hash("write_file", ARGS), ttl=ttl,
                       payload={"tool": "write_file", "args": ARGS}, kind="agent")
    s.close()
    s2 = RunStore(tmp_path / "runs.db", clock=ck)
    s2.recover_after_restart()
    return s2


def _arranque(calls):
    async def start_fn(request, body, resume_id):
        calls.append((body, resume_id))
        return SimpleNamespace(status_code=200)
    return start_fn


def _approve(s, jm, calls, allow=True, models=("m1",), **kw):
    return asyncio.run(rap.handle_approve(_req(s, models), jm, "r1", {"id": "ap1", "allow": allow, **kw}, _arranque(calls)))


def test_incognito_no_guarda_spec(tmp_path):
    s = RunStore(tmp_path / "runs.db")
    assert rap.remember(s, "r1", BODY, incognito=True) is False and s.get("r1") is None
    s.close()


def test_listado_interrumpido_con_aprobacion_pendiente(tmp_path):
    ck = Clock()
    s = _pausado(tmp_path, ck)
    j = JobJournal(tmp_path / "j.json")
    j.write([{"id": "r1", "status": "waiting_approval", "created": 1.0, "cancellable": True, "pending_approvals": 1}])
    jm = JobManager(journal=j)
    jm.attach_store(s)
    it = next(i for i in jm.list() if i["id"] == "r1")
    assert it["status"] == "interrupted" and it["interrupted_reason"] == "approval_pending" and it["pending_approvals"] == 1 and it["resumable"]
    s.close()


def test_aprobar_tras_reinicio_reconstruye_con_mismo_id_y_aviso(tmp_path):
    s = _pausado(tmp_path, Clock())
    calls = []
    r = _approve(s, JobManager(), calls)
    assert r.status_code == 200 and b'"resumed":true' in r.body
    body, rid = calls[0]
    assert rid == "r1" and body["model"] == "m1" and body["messages"][0] == BODY["messages"][0]
    assert body["messages"][-1]["role"] == "system" and "write_file" in body["messages"][-1]["content"] and "hola" in body["messages"][-1]["content"]
    s.close()


def test_reanudacion_ejecuta_una_sola_vez_y_duplicado_no_reejecuta(tmp_path):
    s = _pausado(tmp_path, Clock())
    jm = JobManager()
    ejec = []

    async def go():
        async def start_fn(request, body, resume_id):
            async def factory(job):
                ok = await job.approver(SimpleNamespace(id="ap1", tool="write_file", args=ARGS, preview="p", reason="r", fingerprint="f", extra={}))
                ejec.append(ok)
                return SimpleNamespace(text="ok", rounds=1, hit_limit=False, cancelled=False)
            jm.start(factory, job_id=resume_id)
            return SimpleNamespace(status_code=200)
        r = await rap.handle_approve(_req(s), jm, "r1", {"id": "ap1", "allow": True}, start_fn)
        await jm.get("r1").task
        assert r.status_code == 200
        with pytest.raises(HTTPException) as e:                   # segunda decisión sobre un trabajo ya TERMINADO → 404
            await rap.handle_approve(_req(s), jm, "r1", {"id": "ap1", "allow": True}, start_fn)
        assert e.value.status_code == 404
    asyncio.run(go())
    assert ejec == [True] and s.get_approval("r1", "ap1")["status"] == "consumed"
    s.close()


def test_ttl_vencido_cancela_con_motivo_y_no_ejecuta(tmp_path):
    ck = Clock()
    s = _pausado(tmp_path, ck, ttl=60)
    ck.t += 61
    calls = []
    with pytest.raises(HTTPException) as e:
        _approve(s, JobManager(), calls)
    assert e.value.status_code == 409 and calls == []
    assert s.get("r1")["error"] == "approval_expired"
    s.close()


def test_aprobada_pero_caduca_antes_de_reanudar(tmp_path):
    ck = Clock()
    s = _pausado(tmp_path, ck, ttl=60)
    s.decide_approval("r1", "ap1", True)
    ck.t += 61
    calls = []
    r = asyncio.run(rap.resume(_req(s), s, "r1", "ap1", _arranque(calls)))
    assert r["ok"] is False and r["state"] == "expired" and calls == []
    s.close()


def test_modelo_distinto_cancela(tmp_path):
    s = _pausado(tmp_path, Clock())
    calls = []
    r = _approve(s, JobManager(), calls, models=("otro",))
    assert r.status_code == 409 and calls == []
    run = s.get("r1")
    assert run["status"] == "cancelled" and run["error"] == "model_changed"
    assert s.get_approval("r1", "ap1")["status"] == "invalidated"
    s.close()


def test_sin_spec_es_unknown_y_cancela(tmp_path):
    s = _pausado(tmp_path, Clock(), spec=False)
    calls = []
    r = _approve(s, JobManager(), calls)
    assert r.status_code == 409 and b'"unknown"' in r.body and calls == []
    assert s.get("r1")["status"] == "cancelled" and s.get("r1")["error"] == "resume_unavailable"
    s.close()


def test_carpeta_de_sesion_desaparecida_cancela(tmp_path, monkeypatch):
    ck = Clock()
    s = RunStore(tmp_path / "runs.db", clock=ck)
    rap.remember(s, "r1", {**BODY, "folder_id": "nope"}, incognito=False)
    s.request_approval("r1", "ap1", tool="write_file", args_hash=approval_args_hash("write_file", ARGS), ttl=100,
                       payload={"tool": "write_file", "args": ARGS})
    calls = []
    r = _approve(s, JobManager(), calls)
    assert r.status_code == 409 and calls == [] and s.get("r1")["error"] == "session_missing"
    s.close()


def test_rechazo_tras_reinicio_cierra_sin_reanudar(tmp_path):
    s = _pausado(tmp_path, Clock())
    calls = []
    r = _approve(s, JobManager(), calls, allow=False)
    assert r.status_code == 200 and calls == []
    assert s.get("r1")["status"] == "cancelled" and s.get("r1")["error"] == "approval_denied"
    s.close()


def test_hash_de_payload_alterado_no_se_ejecuta(tmp_path):
    s = RunStore(tmp_path / "runs.db", clock=Clock())
    rap.remember(s, "r1", BODY, incognito=False)
    s.request_approval("r1", "ap1", tool="write_file", args_hash=approval_args_hash("write_file", ARGS), ttl=100,
                       payload={"tool": "write_file", "args": {**ARGS, "path": "otro"}})
    calls = []
    r = _approve(s, JobManager(), calls)
    assert r.status_code == 409 and calls == [] and s.get("r1")["error"] == "approval_invalid"
    s.close()
