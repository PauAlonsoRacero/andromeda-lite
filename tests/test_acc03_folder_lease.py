"""ACC-03 (D5): como mucho UNA tarea que escribe por carpeta; las de solo lectura conviven.

Reproduce V2 (dos trabajos que escriben en la misma carpeta arrancaban los dos) y cubre:
carrera entre hilos del SO, otro proceso, reserva muerta, liberación en todos los caminos, modo plan, hilos de Code,
tareas programadas, segundo plano, que el archivo de reserva no lleva texto de la tarea y la guardia de ruta en worktrees."""
import asyncio
import json
import os
import subprocess
import sys
import threading
import time

import pytest

from app.agent import capabilities as caps_mod
from app.agent.loop import ModelReply
from app.code import folder_lease as FL

SECRETO = "texto secreto de la tarea 7f3a"


# ── unidad: LeaseManager ──────────────────────────────────────────────────────

@pytest.fixture
def lm(tmp_path):
    return FL.LeaseManager(tmp_path / "datos")


def test_segundo_escritor_recibe_folder_busy_y_al_liberar_entra(lm, tmp_path):
    a = lm.acquire(tmp_path, job_id="A", mode="ask", title="Arreglar login")
    with pytest.raises(FL.FolderBusy) as e:
        lm.acquire(tmp_path, job_id="B", mode="ask")
    assert e.value.holder["job_id"] == "A" and e.value.holder["title"] == "Arreglar login" and e.value.holder["same_app"] is True
    assert lm.status(tmp_path)["job_id"] == "A"
    assert a.release()["released"] is True and a.release()["released"] is False        # idempotente
    assert lm.status(tmp_path) is None
    lm.acquire(tmp_path, job_id="B", mode="ask").release()


def test_otra_carpeta_y_otro_worktree_no_chocan(lm, tmp_path):
    (tmp_path / "repo").mkdir()
    (tmp_path / "repo-wt-x").mkdir()
    a = lm.acquire(tmp_path / "repo", job_id="A", mode="ask")
    b = lm.acquire(tmp_path / "repo-wt-x", job_id="B", mode="ask")
    assert a.key != b.key
    # la clave es la ruta RESUELTA: un enlace a la misma carpeta es la misma reserva
    os.symlink(tmp_path / "repo", tmp_path / "enlace")
    with pytest.raises(FL.FolderBusy):
        lm.acquire(tmp_path / "enlace", job_id="C", mode="ask")


def test_carrera_entre_hilos_un_solo_ganador(lm, tmp_path):
    ganadores, ocupados, barrera = [], [], threading.Barrier(12)

    def intento(i):
        barrera.wait()
        try:
            ganadores.append(lm.acquire(tmp_path, job_id=f"j{i}", mode="ask"))
        except FL.FolderBusy:
            ocupados.append(i)
    hs = [threading.Thread(target=intento, args=(i,)) for i in range(12)]
    for h in hs:
        h.start()
    for h in hs:
        h.join()
    assert len(ganadores) == 1 and len(ocupados) == 11


def test_otro_proceso_con_la_misma_carpeta_de_datos_ve_la_reserva(tmp_path):
    """Dos gestores con la misma carpeta de datos son como dos ventanas de la app: el archivo manda."""
    otro = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        datos = tmp_path / "datos"
        uno = FL.LeaseManager(datos)
        le = uno.acquire(tmp_path, job_id="A", mode="ask")
        d = json.loads((datos / FL.LEASE_DIR / f"{le.key}.json").read_text())
        d["pid"] = otro.pid                                     # el titular es OTRO proceso vivo
        (datos / FL.LEASE_DIR / f"{le.key}.json").write_text(json.dumps(d))
        dos = FL.LeaseManager(datos)
        with pytest.raises(FL.FolderBusy) as e:
            dos.acquire(tmp_path, job_id="B", mode="ask")
        assert e.value.holder["same_app"] is False and e.value.holder["title"] == ""
        assert dos.status(tmp_path)["job_id"] == "A"
        otro.kill()
        otro.wait()
        b = dos.acquire(tmp_path, job_id="B", mode="ask")       # proceso muerto → reserva recuperada
        assert b.holder["job_id"] == "B"
    finally:
        if otro.poll() is None:
            otro.kill()


def test_reserva_muerta_se_recupera_con_registro(lm, tmp_path, monkeypatch):
    vistos = []
    from app.observability import diagnostics as dg
    monkeypatch.setattr(dg, "log", lambda *a, **k: vistos.append((a, k)))
    key = FL.lease_key(tmp_path)
    lm.dir.mkdir(parents=True)
    muerto = subprocess.Popen([sys.executable, "-c", "pass"])
    muerto.wait()
    (lm.dir / f"{key}.json").write_text(json.dumps({"key": key, "job_id": "viejo", "pid": muerto.pid, "mode": "ask", "started": 1}))
    le = lm.acquire(tmp_path, job_id="nuevo", mode="ask")
    assert le.holder["job_id"] == "nuevo"
    assert any("recuperada" in a[1] and k["data"]["job"] == "viejo" for a, k in vistos)


def test_titular_vivo_de_este_proceso_nunca_se_recupera_y_uno_terminado_si(lm, tmp_path):
    vivo = {"v": True}
    a = lm.acquire(tmp_path, job_id="A", mode="ask")
    a.bind("A", lambda: vivo["v"])
    with pytest.raises(FL.FolderBusy):
        lm.acquire(tmp_path, job_id="B", mode="ask")
    vivo["v"] = False                                            # el trabajo acabó sin liberar (camino olvidado)
    assert lm.acquire(tmp_path, job_id="B", mode="ask").holder["job_id"] == "B"


def test_archivo_de_reserva_sin_texto_de_la_tarea_y_0600(lm, tmp_path):
    le = lm.acquire(tmp_path, job_id="A", mode="ask", conv="code:abc", title=SECRETO)
    f = lm.dir / f"{le.key}.json"
    raw = f.read_text()
    assert SECRETO not in raw and set(json.loads(raw)) == {"key", "job_id", "conv", "mode", "origin", "pid", "started"}
    if os.name == "posix":
        assert f.stat().st_mode & 0o777 == 0o600
    inc = FL.LeaseManager(tmp_path / "d2").acquire(tmp_path, job_id="I", mode="ask", conv="code:abc", title=SECRETO, incognito=True)
    assert inc.title == "" and inc.holder["conv"] == ""


def test_al_liberar_informa_del_segundo_plano_sin_matarlo(lm, tmp_path, monkeypatch):
    from app.agent import background
    raiz = str(tmp_path.resolve())
    monkeypatch.setattr(background, "listing", lambda s=None: [
        {"id": "bg1", "port": 5173, "alive": True, "session": raiz, "command": SECRETO},
        {"id": "bg2", "port": None, "alive": False, "session": raiz, "command": "x"}] if s == raiz else [])
    parados = []
    monkeypatch.setattr(background, "stop", lambda bid, *a, **k: parados.append(bid))
    r = lm.acquire(tmp_path, job_id="A", mode="ask").release()
    assert r["background"] == [{"id": "bg1", "port": 5173}] and parados == [] and SECRETO not in json.dumps(r)


# ── trabajos reales por la API (Ollama falso) ─────────────────────────────────

@pytest.fixture
def cli(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.code import threads as T
    proy = tmp_path / "proy"
    proy.mkdir()
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws0"))
    (tmp_path / "ws0").mkdir()
    T._STORES.clear()
    FL._MANAGERS.clear()
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}
        j = c.post("/api/code/folders", headers=h, json={"path": str(proy)}).json()
        yield c, h, (j.get("id") or j["folder"]["id"]), proy
    T._STORES.clear()
    FL._MANAGERS.clear()


class Freno:
    """Modelo falso que no contesta hasta que se suelta (el trabajo queda «escribiendo»)."""

    def __init__(self, texto="hecho", falla=False):
        self.ev, self.texto, self.falla, self.llamadas = threading.Event(), texto, falla, 0

    def __call__(self, *a, **k):
        async def chat(messages, opts):
            self.llamadas += 1
            await asyncio.to_thread(self.ev.wait, 20)
            if self.falla:
                raise RuntimeError("fallo del modelo")
            return ModelReply(self.texto)
        return chat


@pytest.fixture
def fake(monkeypatch):
    import app.routes.agent as ar

    async def caps(*a, **k):
        return caps_mod.ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)

    def poner(freno):
        monkeypatch.setattr(ar, "make_chat", freno)
        return freno
    return poner


def _job(c, h, fid=None, texto="Edita el README", **extra):
    body = {"messages": [{"role": "user", "content": texto}], "model": "m", **({"folder_id": fid} if fid else {}), **extra}
    return c.post("/api/agent/jobs", headers=h, json=body)


def _hasta(c, h, jid, estados, t=15):
    fin = time.time() + t
    while time.time() < fin:
        st = c.get(f"/api/agent/jobs/{jid}", headers=h).json()["status"]
        if st in estados:
            return st
        time.sleep(0.05)
    raise AssertionError(st)


def test_v2_dos_trabajos_que_escriben_en_la_misma_carpeta(cli, fake):
    """V2: hoy arrancan los dos. Con la reserva, el segundo recibe 409 err.folder_busy con el título y dos salidas."""
    c, h, fid, proy = cli
    fr = fake(Freno())
    a = _job(c, h, fid, texto="Arreglar el login")
    assert a.status_code == 200, a.text
    b = _job(c, h, fid, texto="Otra cosa")
    assert b.status_code == 409, b.text
    d = b.json()
    assert d["error_key"] == "err.folder_busy" and d["holder"]["job_id"] == a.json()["job_id"]
    assert d["holder"]["title"].startswith("Arreglar el login") and d["options"] == ["wait", "worktree"]
    lease = c.get(f"/api/code/folders/{fid}/lease", headers=h).json()
    assert lease["busy"] is True and lease["holder"]["job_id"] == a.json()["job_id"]
    fr.ev.set()
    _hasta(c, h, a.json()["job_id"], ("done",))
    assert c.get(f"/api/code/folders/{fid}/lease", headers=h).json() == {"busy": False, "holder": None}
    assert _job(c, h, fid).status_code == 200                    # al terminar, entra el siguiente


def test_modo_plan_convive_con_el_que_escribe(cli, fake):
    c, h, fid, proy = cli
    fr = fake(Freno())
    assert _job(c, h, fid).status_code == 200
    assert _job(c, h, fid, mode="plan").status_code == 200
    assert _job(c, h, fid, permission_mode="plan").status_code == 200
    assert _job(c, h, fid, permission_mode="accept_edits").status_code == 409
    fr.ev.set()


@pytest.mark.parametrize("como", ["cancel", "error"])
def test_cancelar_y_error_liberan(cli, fake, como):
    c, h, fid, proy = cli
    fr = fake(Freno(falla=como == "error"))
    jid = _job(c, h, fid).json()["job_id"]
    if como == "cancel":
        assert c.post(f"/api/agent/jobs/{jid}/cancel", headers=h).status_code == 200
    fr.ev.set()
    _hasta(c, h, jid, ("cancelled", "error"))
    fin = time.time() + 5
    while c.get(f"/api/code/folders/{fid}/lease", headers=h).json()["busy"] and time.time() < fin:
        time.sleep(0.05)
    fake(Freno()).ev.set()
    assert _job(c, h, fid).status_code == 200


def test_arranque_fallido_no_deja_la_carpeta_reservada(cli, fake):
    c, h, fid, proy = cli
    fake(Freno()).ev.set()
    assert _job(c, h, fid, permission_mode="nada").status_code == 400     # falla DESPUÉS de reservar
    assert c.get(f"/api/code/folders/{fid}/lease", headers=h).json()["busy"] is False


def test_workspace_global_tambien_se_reserva_y_proyectos_distintos_no(cli, fake):
    c, h, fid, proy = cli
    fr = fake(Freno())
    assert _job(c, h).status_code == 200                         # chat en modo agente: workspace global
    r = _job(c, h)
    assert r.status_code == 409 and r.json()["error_key"] == "err.folder_busy"
    assert _job(c, h, fid).status_code == 200                    # la carpeta de Code es otra raíz
    fr.ev.set()


def test_incognito_reserva_sin_titulo(cli, fake):
    c, h, fid, proy = cli
    fr = fake(Freno())
    assert _job(c, h, fid, texto=SECRETO, incognito=True).status_code == 200
    r = _job(c, h, fid)
    assert r.status_code == 409 and r.json()["holder"]["title"] == "" and SECRETO not in r.text
    fr.ev.set()


def test_cerrar_la_app_libera(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws0"))
    (tmp_path / "ws0").mkdir()
    FL._MANAGERS.clear()
    import app.routes.agent as ar

    async def caps(*a, **k):
        return caps_mod.ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)
    fr = Freno()
    monkeypatch.setattr(ar, "make_chat", fr)
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}
        assert _job(c, h).status_code == 200
    fr.ev.set()
    assert list((tmp_path / "datos" / FL.LEASE_DIR).glob("*.json")) == []


# ── hilos de Code ─────────────────────────────────────────────────────────────

def test_un_hilo_espera_en_cola_si_la_carpeta_esta_ocupada(cli, fake, monkeypatch):
    """Antes: un hilo y un trabajo de la persona (o dos hilos) escribían a la vez. Ahora el hilo espera y luego arranca."""
    from app.code import threads as T
    c, h, fid, proy = cli
    monkeypatch.setattr(T, "_foreground_busy", lambda jm, ids: False)   # aislar la regla nueva de la de «la persona primero»
    fr = fake(Freno("Listo."))
    jid = _job(c, h, fid).json()["job_id"]
    tid = c.post("/api/code/threads", headers=h, json={"folder_id": fid, "task": "Algo", "model": "m"}).json()["thread"]["id"]
    time.sleep(1.5)
    t = c.get(f"/api/code/threads/{tid}", headers=h).json()["thread"]
    assert t["state"] == "queued" and t["note"] == "folder_busy" and not t.get("job_id")
    fr.ev.set()
    _hasta(c, h, jid, ("done",))
    fin = time.time() + 15
    while time.time() < fin:
        t = c.get(f"/api/code/threads/{tid}", headers=h).json()["thread"]
        if t["state"] in ("review_ready", "done"):
            break
        time.sleep(0.1)
    assert t["state"] in ("review_ready", "done"), t


def test_hilo_que_choca_al_arrancar_vuelve_a_la_cola(cli, monkeypatch):
    """Carrera: entre mirar y arrancar, otro se llevó la carpeta. El hilo no falla: vuelve a la cola."""
    from app.code import threads as T
    c, h, fid, proy = cli
    st = T.store_for(os.environ["ANDROMEDA_DATA_DIR"])
    t = st.create(fid, "Algo", model="m")
    st.update(t["id"], pending=1)

    async def start(req, body):
        return FL.busy_response({"job_id": "x", "title": "", "mode": "ask", "origin": "job", "started": 0, "same_app": True}, fid)
    runner = T.ThreadRunner(c.app, st, start_job=start)
    asyncio.run(runner._start(st.get(t["id"])))
    t2 = st.get(t["id"])
    assert t2["state"] == "queued" and int(t2["pending"]) == 1 and t2["note"] == "folder_busy"


# ── tareas programadas ────────────────────────────────────────────────────────

def test_tarea_programada_que_escribe_se_salta_si_la_carpeta_esta_ocupada(tmp_path, monkeypatch):
    from datetime import datetime, timedelta
    from types import SimpleNamespace

    from app.core import schedule_agent as SA
    from app.core import paths
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws0"))
    (tmp_path / "ws0").mkdir()
    FL._MANAGERS.clear()
    from app.core.workspace import get_workspace_root
    otro = FL.manager_for(paths.data_dir()).acquire(get_workspace_root(), job_id="A", mode="ask", title="Chat")
    app = SimpleNamespace(state=SimpleNamespace(registry=SimpleNamespace(available_models=["m"], orchestrator_model="m"),
                                                settings=SimpleNamespace(ollama_base_url="http://127.0.0.1:1")))
    run = SA.make_agent_runner(app)
    task = {"id": "s1", "tools": "act", "prompt": "escribe", "grant_until": (datetime.now() + timedelta(hours=1)).isoformat()}
    with pytest.raises(FL.FolderBusy):
        asyncio.run(run(task))
    otro.release()


def test_el_programador_registra_skipped_busy(tmp_path):
    from datetime import datetime

    from app.core.schedules import Scheduler, ScheduleStore
    ahora = datetime(2026, 10, 19, 10, 0)
    st = ScheduleStore(tmp_path / "s.db")
    t = st.create({"title": "Escribe", "prompt": "escribe", "kind": "daily", "at": "08:30"}, ahora)

    async def runner(task):
        raise FL.FolderBusy({"job_id": "A"})
    r = asyncio.run(Scheduler(st, runner, clock=lambda: ahora).run_task(t))
    assert r["last_status"] == "skipped_busy" and int(r.get("attempts") or 0) == 0


# ── guardia de ruta en worktrees ──────────────────────────────────────────────

def test_worktree_no_escribe_en_el_checkout_principal(tmp_path):
    from app.core.workspace import Workspace, WorkspaceError
    repo, wt = tmp_path / "repo", tmp_path / "repo-wt-x"
    repo.mkdir()
    wt.mkdir()
    (repo / "a.txt").write_text("base")
    os.symlink(repo, wt / "principal")                          # symlink al checkout principal
    os.symlink(repo / "a.txt", wt / "a.txt")
    ws = Workspace(root=wt)
    for ruta in ("principal/a.txt", "../repo/a.txt", str(repo / "a.txt"), "a.txt", "sub/../../repo/a.txt"):
        with pytest.raises(WorkspaceError):
            ws.write(ruta, "pisado")
    assert (repo / "a.txt").read_text() == "base"


def test_run_command_en_worktree_solo_puede_escribir_el_worktree(tmp_path):
    """`cd ..` dentro de un comando: el sandbox solo deja escribir la raíz del trabajo (el worktree), nunca el principal."""
    from app.agent import sandbox
    repo, wt = tmp_path / "repo", tmp_path / "repo-wt-x"
    repo.mkdir()
    wt.mkdir()
    perfil = sandbox.seatbelt_profile(wt)
    linea = next(x for x in perfil.splitlines() if x.startswith("(allow file-write*"))
    assert f'(subpath "{wt.resolve()}")' in linea and f'(subpath "{repo.resolve()}")' not in linea
    args = sandbox._bwrap_args(wt, False)
    montados = [args[i + 1] for i, x in enumerate(args) if x == "--bind"]
    assert montados == [str(wt.resolve())] and str(repo.resolve()) not in args


def test_ui6_concurrent_answers_and_exclusive_writer(cli, fake):
    c, h, _, _ = cli
    fr = fake(Freno())
    try:
        assert _job(c, h, texto="¿Cuál es la capital de Italia?", conv_id="a").status_code == 200
        assert _job(c, h, texto="Escribe tres frases. No uses herramientas.", conv_id="b").status_code == 200
        assert _job(c, h, conv_id="c").status_code == 200
        assert _job(c, h, conv_id="d").status_code == 409
    finally:
        fr.ev.set()
