"""PMN — cableado final: cierre con trabajo vivo (rutas), planificador en pausa al suspender y gancho de programaciones perdidas."""
import asyncio
import types
from datetime import datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import power_policy as pp
from app.core import schedules
from app.core.runs.store import RunStore
from app.routes import runs as runs_routes


def _app(tmp_path):
    app = FastAPI()
    app.state.run_store = RunStore(tmp_path / "runs.db")
    app.include_router(runs_routes.router)
    return app


def test_sin_trabajo_vivo_el_cierre_sale(tmp_path):
    c = TestClient(_app(tmp_path))
    d = c.get("/api/runs/active-summary").json()
    assert d["jobs"] == 0 and d["approvals_pending"] == 0 and d["action"] == "quit"


def test_con_un_run_vivo_pregunta_y_ofrece_las_tres_opciones(tmp_path):
    app = _app(tmp_path)
    app.state.run_store.start("r1", project_id=None, kind="agent")
    d = TestClient(app).get("/api/runs/active-summary").json()
    assert d["jobs"] == 1 and d["action"] == "prompt" and set(d["choices"]) == {"keep_open", "checkpoint_and_quit", "cancel_and_quit"}


def test_cancelar_y_salir_pide_cancelar_pero_no_toca_aprobaciones(tmp_path):
    app = _app(tmp_path)
    s = app.state.run_store
    s.start("r1", project_id=None, kind="agent")
    s.request_approval("r1", "ap1", tool="write_file", args_hash="x", ttl=60)
    c = TestClient(app)
    out = c.post("/api/runs/shutdown", json={"choice": "cancel_and_quit"}).json()
    assert out["job_state"] == "cancelled" and out["cancel_requested"] == 1 and out["approvals_changed"] is False
    assert s.get_approval("r1", "ap1")["status"] == "pending"          # cerrar nunca resuelve una aprobación


def test_checkpoint_no_cancela_y_una_opcion_desconocida_no_hace_nada(tmp_path):
    app = _app(tmp_path)
    app.state.run_store.start("r1", project_id=None, kind="agent")
    c = TestClient(app)
    assert c.post("/api/runs/shutdown", json={"choice": "checkpoint_and_quit"}).json()["cancel_requested"] == 0
    out = c.post("/api/runs/shutdown", json={"choice": "rm -rf"}).json()
    assert out["steps"] == [] and out["cancel_requested"] == 0
    assert app.state.run_store.cancel_requested("r1") is False


def test_planificador_no_lanza_con_el_equipo_suspendido_y_si_al_reanudar(tmp_path, monkeypatch):
    monkeypatch.setattr(pp, "POLICY", pp.PowerPolicy())          # política propia: no contamina a otros tests con «reanudando»
    ahora = datetime(2026, 12, 6, 10, 0)
    st = schedules.ScheduleStore(tmp_path / "s.db")
    vistos = []

    async def runner(task):
        vistos.append(task["id"])
        return "hecho"

    t = st.create({"title": "t", "prompt": "hola", "kind": "daily", "at": "09:00"}, ahora - timedelta(days=1))   # vencida hoy a las 09:00
    sc = schedules.Scheduler(st, runner, clock=lambda: ahora)
    pp.POLICY.on_suspend()
    assert asyncio.run(sc.tick()) == 0 and vistos == []                  # suspendido: no se lanza
    pp.POLICY.on_resume()
    assert asyncio.run(sc.tick()) == 1 and vistos == [t["id"]]           # al reanudar sale (nada se perdió)


def test_gancho_de_arranque_no_crea_el_coordinador_si_nadie_lo_uso(tmp_path, monkeypatch):
    from app.core import paths
    from app.routes import schedules as sr
    monkeypatch.setattr(paths, "data_dir", lambda: tmp_path)
    app = types.SimpleNamespace(state=types.SimpleNamespace())
    app.state.run_store = None
    store = sr.init_schedules(app, tmp_path)
    app.state.scheduler.before_realign(store, datetime.now())
    assert not (tmp_path / "coordinator.db").exists() and getattr(app.state, "coordinator", None) is None


def test_json_roto_de_un_efecto_no_se_ejecuta_con_argumentos_vacios():
    """Antes `args` roto → `{}` y la herramienta se ejecutaba igualmente. Ahora un efecto con argumentos reparados no se ejecuta."""
    from app.agent.json_repair import parse_json, tool_effectful_ok
    roto = parse_json('{"path": "a.txt", "content": "hola"')            # llave sin cerrar
    assert roto.ok and roto.repaired
    assert tool_effectful_ok(roto, effectful=True, shown_to_user=False) is False
    assert tool_effectful_ok(roto, effectful=False, shown_to_user=False) is True
    assert "tool_effectful_ok" in open("backend/app/harness/query_loop.py", encoding="utf-8").read()


def test_s01_el_index_solo_da_el_token_con_el_secreto_de_arranque(monkeypatch, tmp_path):
    """S-01: con ANDROMEDA_BOOT_SECRET (lo fija desktop.py) un proceso local sin ese secreto ni cookie no recibe el token."""
    import os
    from app import create_app
    dist = os.path.join(os.getcwd(), "frontend", "dist", "index.html")
    if not os.path.exists(dist):
        import pytest
        pytest.skip("sin frontend/dist en este entorno")
    monkeypatch.setenv("ANDROMEDA_FRONTEND_DIST", os.path.join(os.getcwd(), "frontend", "dist"))
    monkeypatch.setenv("ANDROMEDA_BOOT_SECRET", "secreto-de-prueba")
    c = TestClient(create_app())
    assert "andromeda-token" not in c.get("/").text
    assert "andromeda-token" not in c.get("/?v=otro").text
    con = c.get("/?v=secreto-de-prueba")
    assert "andromeda-token" in con.text
    # la propia ventana, ya con cookie, puede recargar sin el parámetro
    assert "andromeda-token" in c.get("/", headers={"cookie": con.headers["set-cookie"].split(";")[0]}).text


def test_rutas_pmn_de_memoria_proyectos_y_metricas_responden_y_fallan_cerrado(tmp_path, monkeypatch):
    """Cobertura HTTP real (create_app) de las rutas PMN de ámbito, política, promoción, contexto y análisis."""
    from app import create_app
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    c = TestClient(create_app())
    with c:
        pid = "proyecto-0001"
        assert c.get(f"/api/memory-review/scope/{pid}").json() == {"read_global": True}
        assert c.put(f"/api/memory-review/scope/{pid}", json={"read_global": False}).json() == {"read_global": False}
        assert c.put(f"/api/memory-review/scope/{pid}", json={"read_global": "no"}).status_code == 422       # no booleano: falla cerrado
        pol = c.get("/api/memory-review/policy", params={"mode": "read_only"}).json()
        assert pol["effective"]["write"] is False and set(pol["presets"]) == {"normal", "history_no_memory", "read_only", "temporary"}
        assert c.get("/api/memory-review/promote/no-existe").status_code == 404
        assert c.post("/api/memory-review/promote/no-existe", json={"confirm": True}).status_code == 404
        assert c.post("/api/memory-review/run", json={"use_model": False}).status_code in (200, 409, 429)
        assert c.post("/api/memory-review/run/cancel").status_code == 200
        assert c.post(f"/api/projects/{pid}/context-preview", json={}).status_code == 404
        assert c.post(f"/api/projects/{pid}/instructions/analyze", json={"instructions": "x", "revision": 1}).status_code in (404, 422)
        assert c.get("/api/metrics/agent/real-use").status_code == 200
        assert c.post("/api/coordinator/changes/no-existe/accept", json={}).status_code in (400, 404, 409, 422)


def test_componentes_pmn_nuevos_estan_montados_y_no_aprueban_nada():
    """Cobertura de fuente (sin navegador) de los componentes nuevos de la interfaz."""
    import pathlib
    src = pathlib.Path("frontend/src")
    leer = lambda f: (src / f).read_text(encoding="utf-8")                      # noqa: E731
    assert "<CloseGuard />" in leer("App.jsx") and "<PmnHub " in leer("App.jsx") and "<LiveRegion />" in leer("App.jsx")
    assert "<CoordinatorBoard projectId=" in leer("components/ProjectsPanel.jsx")
    assert "<ScopeToggle " in leer("components/ProjectContext.jsx")
    for f in ("components/CloseGuard.jsx", "components/MemoryScope.jsx", "components/PmnHub.jsx", "components/LiveRegion.jsx"):
        assert "/approve" not in leer(f) and "decide_approval" not in leer(f)    # ningún componente nuevo resuelve aprobaciones
