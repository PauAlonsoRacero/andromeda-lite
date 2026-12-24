"""CODE-08: panel de tareas (trabajos, subagentes, segundo plano): lista/estado, cancelar de verdad, presupuesto visible, reinicio."""
import asyncio
import os
import signal
import sys
import time

import pytest
from fastapi.testclient import TestClient

from app.agent.commands import run_argv
from app.agent.jobs import Job, JobJournal, JobManager, summarize
from app.agent.loop import AgentResult


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8") as fh:                     # un zombi ya no cuenta como vivo
            return "State:\tZ" not in fh.read()
    except OSError:
        return True


def test_resumen_de_un_trabajo_incluye_estado_presupuesto_y_contadores():
    j = Job(id="a1", meta={"task": "arregla el bug del login", "max_rounds": 12, "conv": "c1"})
    j.events += [{"type": "assistant", "round": 1, "text": "x", "calls": 1}, {"type": "tool", "name": "explore", "ok": True},
                 {"type": "subagent_start", "name": "lector"}, {"type": "subagent_done", "name": "lector", "ok": True},
                 {"type": "assistant", "round": 2, "text": "y", "calls": 0}]
    s = summarize(j)
    assert s["status"] == "running" and s["title"].startswith("arregla")
    assert s["budget"] == {"max_rounds": 12, "rounds": 2}
    assert s["subtasks"] == 2 and s["cancellable"] is True and s["conv"] == "c1"


def test_en_incognito_el_resumen_no_lleva_el_texto_de_la_tarea():
    j = Job(id="a2", meta={"task": "secreto", "incognito": True, "max_rounds": 3})
    assert summarize(j)["title"] == ""


def test_listar_ordena_recientes_primero_y_filtra_terminados():
    async def go():
        jm = JobManager()
        async def quick(job):
            return AgentResult(text="ok", rounds=1)
        a = jm.start(quick)
        await asyncio.sleep(0.05)
        async def slow(job):
            await asyncio.sleep(30)
        b = jm.start(slow)
        await asyncio.sleep(0.02)
        todos = jm.list()
        activos = jm.list(active_only=True)
        jm.cancel(b.id)
        await asyncio.sleep(0.05)
        return a.id, b.id, [x["id"] for x in todos], [x["id"] for x in activos]
    a, b, todos, activos = asyncio.run(go())
    assert todos == [b, a] and activos == [b]


def _pids_con_marca(marca: str) -> list[int]:
    """PIDs del HOST cuya línea de comandos lleva la marca. No se usa el pid que escribe el hijo: dentro de bwrap/unshare el hijo
    vive en un espacio de PIDs propio y su `getpid()` (p. ej. 3) es OTRO proceso en el host (ENV-MLOPS-06: así «fallaba» en la VM)."""
    out = []
    for d in os.listdir("/proc"):
        if d.isdigit() and int(d) != os.getpid():
            try:
                raw = open(f"/proc/{d}/cmdline", "rb").read()
            except OSError:
                continue
            if marca.encode() in raw and _alive(int(d)):
                out.append(int(d))
    return out


@pytest.mark.skipif(not os.path.isdir("/proc"), reason="necesita /proc (Linux)")
def test_cancelar_mata_el_proceso_real_y_a_sus_hijos(tmp_path):
    marca = f"andromeda-cancel-{os.getpid()}-{time.time_ns()}"
    script = (f"import subprocess,sys,time\nsubprocess.Popen([sys.executable,'-c','import time;time.sleep(60)  # {marca}'])\n"
              f"time.sleep(60)  # {marca}")

    async def go():
        jm = JobManager()
        async def factory(job):
            await run_argv([sys.executable, "-c", script], tmp_path, timeout=120)
            return AgentResult(text="", rounds=1)
        job = jm.start(factory)
        for _ in range(100):
            if len(_pids_con_marca(marca)) >= 2:                     # el padre y su hijo
                break
            await asyncio.sleep(0.05)
        vivos = _pids_con_marca(marca)
        assert len(vivos) >= 2, "el comando no llegó a arrancar su hijo"
        t0 = time.time()
        assert jm.cancel(job.id)
        for _ in range(200):                                   # tras CANCEL_GRACE_S se corta la tarea (no coopera)
            if job.status == "cancelled" and job.task.done():
                break
            await asyncio.sleep(0.1)
        return job, time.time() - t0
    job, dt = asyncio.run(go())
    for _ in range(40):
        if not _pids_con_marca(marca):
            break
        time.sleep(0.1)
    assert _pids_con_marca(marca) == [], "algún proceso del árbol siguió vivo tras cancelar"
    assert job.status == "cancelled" and dt < 15


def test_el_diario_sobrevive_al_reinicio_y_marca_lo_pendiente_como_interrumpido(tmp_path):
    p = tmp_path / "jobs.json"
    async def go():
        jm = JobManager(journal=JobJournal(p))
        async def slow(job):
            await asyncio.sleep(30)
        job = jm.start(slow)
        job.meta = {"task": "larga", "max_rounds": 9, "conv": "c9"}
        jm.save(job)
        async def quick(job):
            return AgentResult(text="ok", rounds=1)
        d = jm.start(quick)
        await asyncio.sleep(0.05)
        snapshot[0] = p.read_text()                             # lo que habría en disco si el proceso muriera ahora
        return job.id, d.id
    snapshot = [""]
    run_id, done_id = asyncio.run(go())
    p.write_text(snapshot[0])
    # «reinicio»: otro gestor sobre el mismo diario
    jm2 = JobManager(journal=JobJournal(p))
    by = {x["id"]: x for x in jm2.list()}
    assert by[run_id]["status"] == "interrupted" and by[run_id]["title"] == "larga" and by[run_id]["cancellable"] is False
    assert by[done_id]["status"] == "done"
    assert jm2.cancel(run_id) is False


def test_el_diario_no_guarda_nada_de_incognito(tmp_path):
    p = tmp_path / "jobs.json"
    async def go():
        jm = JobManager(journal=JobJournal(p))
        async def quick(job):
            return AgentResult(text="ok", rounds=1)
        job = jm.start(quick)
        job.meta = {"task": "no me guardes", "incognito": True}
        jm.save(job)
        await asyncio.sleep(0.05)
        jm.save(job)
    asyncio.run(go())
    assert not p.exists() or "no me guardes" not in p.read_text()
    assert JobManager(journal=JobJournal(p)).list() == []


def test_http_lista_cancela_y_404(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws0"))
    (tmp_path / "ws0").mkdir(exist_ok=True)
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}
        assert c.get("/api/agent/jobs", headers=h).json() == {"jobs": []}
        from app.routes.agent import _jobs

        class R:
            def __init__(self, a): self.app = a
        jm = _jobs(R(app))
        j = Job(id="x1", meta={"task": "tarea larga", "max_rounds": 5, "conv": "c"})
        jm._jobs[j.id] = j
        items = c.get("/api/agent/jobs", headers=h).json()["jobs"]
        assert items[0]["id"] == "x1" and items[0]["budget"] == {"max_rounds": 5, "rounds": 0} and items[0]["cancellable"] is True
        assert c.get("/api/agent/jobs?active=1", headers=h).json()["jobs"][0]["id"] == "x1"
        assert c.post("/api/agent/jobs/nope/cancel", headers=h).status_code == 404
        assert c.post("/api/agent/jobs/x1/cancel", headers=h).json() == {"cancelled": True}
        assert j.cancel.is_set()
