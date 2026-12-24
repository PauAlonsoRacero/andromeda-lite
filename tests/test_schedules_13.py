"""Tareas programadas (1.3): validación, cálculo de la próxima ejecución, ejecución de una en una y rutas."""
import asyncio
import logging
from datetime import datetime, timedelta

import pytest

from app.core.schedules import Scheduler, ScheduleError, ScheduleStore, next_run, validate

logging.disable(logging.CRITICAL)
LUN = datetime(2026, 10, 19, 10, 0)           # lunes


def tarea(**k):
    base = {"title": "Resumen", "prompt": "Resume las noticias", "kind": "daily", "at": "08:30"}
    base.update(k)
    return base


def test_validacion():
    v = validate(tarea())
    assert v["enabled"] == 1 and v["days"] == [] and v["every_min"] is None
    for malo in (tarea(title=" "), tarea(prompt=""), tarea(prompt="x" * 4001), tarea(kind="x"), tarea(at="25:00"),
                 tarea(at="8:30"), tarea(kind="weekly", days=[]), tarea(kind="weekly", days=[7]), tarea(kind="weekly", days=[True]),
                 tarea(kind="interval", every_min=5), tarea(kind="interval", every_min="60"), tarea(kind="once", at="ayer")):
        with pytest.raises(ScheduleError):
            validate(malo)
    assert validate(tarea(kind="weekly", days=[4, 0, 0]))["days"] == [0, 4]
    assert validate(tarea(title="t" * 200))["title"] == "t" * 80


def test_proxima_ejecucion():
    d = {"kind": "daily", "at": "08:30", "days": [], "last_run": None}
    assert next_run(d, LUN) == datetime(2026, 10, 20, 8, 30)                       # hoy ya pasó → mañana
    assert next_run(d, datetime(2026, 10, 19, 7, 0)) == datetime(2026, 10, 19, 8, 30)
    assert next_run({**d, "at": "10:00"}, LUN) == datetime(2026, 10, 20, 10, 0)    # estrictamente posterior
    w = {"kind": "weekly", "at": "09:00", "days": [2, 4], "last_run": None}        # miércoles y viernes
    assert next_run(w, LUN) == datetime(2026, 10, 21, 9, 0)
    assert next_run(w, datetime(2026, 10, 23, 9, 30)) == datetime(2026, 10, 28, 9, 0)
    i = {"kind": "interval", "every_min": 60, "last_run": None}
    assert next_run(i, LUN) == LUN + timedelta(hours=1)
    assert next_run({**i, "last_run": (LUN - timedelta(minutes=20)).isoformat()}, LUN) == LUN + timedelta(minutes=40)
    assert next_run({**i, "last_run": (LUN - timedelta(days=3)).isoformat()}, LUN) == LUN + timedelta(hours=1)   # app cerrada: sin recuperar
    o = {"kind": "once", "at": "2026-10-19T12:00:00", "last_run": None}
    assert next_run(o, LUN) == datetime(2026, 10, 19, 12, 0)
    assert next_run({**o, "at": "2026-10-19T09:00:00"}, LUN) == datetime(2026, 10, 19, 9, 0)   # pasó hace < 1 día: vence ya
    assert next_run({**o, "at": "2026-10-17T09:00:00"}, LUN) is None                          # hace más de un día: se descarta
    assert next_run({**o, "last_run": "x"}, LUN) is None


def test_store_crud_y_limites(tmp_path):
    st = ScheduleStore(tmp_path / "s.db")
    t = st.create(tarea(), LUN)
    assert t["next_run"] == "2026-10-20T08:30:00" and t["enabled"] is True and len(t["id"]) == 12
    u = st.update(t["id"], {"at": "07:00", "enabled": False}, LUN)
    assert u["at"] == "07:00" and u["next_run"] is None and u["enabled"] is False
    assert st.update(t["id"], {"enabled": True}, LUN)["next_run"] == "2026-10-20T07:00:00"
    with pytest.raises(ScheduleError):
        st.update(t["id"], {"at": "99:99"}, LUN)
    assert st.update("nada", {"title": "x"}, LUN) is None
    assert st.delete(t["id"]) and not st.delete(t["id"])
    for i in range(20):
        st.create(tarea(title=f"t{i}"), LUN)
    with pytest.raises(ScheduleError, match="máximo"):
        st.create(tarea(), LUN)


def test_scheduler_ejecuta_una_a_una_y_registra(tmp_path):
    st = ScheduleStore(tmp_path / "s.db")
    a = st.create(tarea(kind="interval", every_min=15, at=None, title="A"), LUN)
    b = st.create(tarea(kind="interval", every_min=15, at=None, title="B", prompt="falla"), LUN)
    st.create(tarea(kind="interval", every_min=15, at=None, title="C", enabled=False), LUN)
    visto, ahora = [], [LUN]

    async def runner(t):
        visto.append(t["title"])
        if t["prompt"] == "falla":
            raise RuntimeError("modelo caído")
        return "resultado"
    s = Scheduler(st, runner, clock=lambda: ahora[0])
    assert asyncio.run(s.tick()) == 0                                              # aún no toca
    ahora[0] = LUN + timedelta(minutes=16)
    assert asyncio.run(s.tick()) == 2 and visto == ["A", "B"]                      # la desactivada no corre
    ra, rb = st.get(a["id"]), st.get(b["id"])
    assert ra["last_status"] == "ok" and ra["last_output"] == "resultado" and ra["next_run"] == (ahora[0] + timedelta(minutes=15)).isoformat()
    assert rb["last_status"] == "retrying" and "modelo caído" in rb["last_output"]       # el primer fallo se reintenta (ver test_watch_13)
    assert asyncio.run(s.tick()) == 0                                              # recién ejecutadas: no se repiten
    assert s.running is None


def test_scheduler_timeout_y_vacio_y_una_vez(tmp_path):
    st = ScheduleStore(tmp_path / "s.db")
    t1 = st.create(tarea(kind="interval", every_min=15, at=None), LUN)
    o = st.create(tarea(kind="once", at=(LUN + timedelta(hours=1)).isoformat(), title="una vez"), LUN)

    async def lento(t):
        await asyncio.sleep(5)
    s = Scheduler(st, lento, clock=lambda: LUN + timedelta(hours=2), timeout_s=0.05)
    asyncio.run(s.tick())
    assert st.get(t1["id"])["last_status"] == "retrying" and "timeout" in st.get(t1["id"])["last_output"]
    for min_ in (30, 60):                                                          # agotados los reintentos, el fallo queda registrado
        s.clock = lambda m=min_: LUN + timedelta(hours=2, minutes=m)
        asyncio.run(s.tick())
    assert st.get(t1["id"])["last_status"] == "timeout"
    ro = st.get(o["id"])
    assert ro["last_status"] == "timeout" and ro["enabled"] is False and ro["next_run"] is None      # una vez: se apaga

    async def vacio(t):
        return "  "
    st2 = ScheduleStore(tmp_path / "s2.db")
    x = st2.create(tarea(kind="interval", every_min=15, at=None), LUN)
    asyncio.run(Scheduler(st2, vacio, clock=lambda: LUN + timedelta(hours=1)).tick())
    assert st2.get(x["id"])["last_status"] == "empty"


def test_realign_no_recupera_lo_perdido_salvo_las_de_una_vez(tmp_path):
    st = ScheduleStore(tmp_path / "s.db")
    i = st.create(tarea(kind="interval", every_min=60, at=None), LUN)
    o = st.create(tarea(kind="once", at=(LUN + timedelta(hours=1)).isoformat()), LUN)
    viejo = st.create(tarea(kind="once", at=(LUN + timedelta(hours=2)).isoformat()), LUN)
    tarde = LUN + timedelta(hours=1, minutes=30)                                    # la app estuvo cerrada
    st.realign(tarde)
    assert st.get(i["id"])["next_run"] == (tarde + timedelta(hours=1)).isoformat()   # periódica: a partir de ahora
    assert st.get(o["id"])["next_run"] == tarde.isoformat()                          # una vez pendiente (< 1 día): corre ya
    assert st.get(viejo["id"])["next_run"] == (LUN + timedelta(hours=2)).isoformat()
    muy_tarde = LUN + timedelta(days=3)
    st.realign(muy_tarde)
    assert st.get(o["id"])["next_run"] is None                                       # pasó más de un día: se descarta


def test_rutas(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    from tests.test_improve_13 import _ollama
    vistos = []
    srv = _ollama("Titulares: nada nuevo.", vistos)
    try:
        with _client(tmp_path, monkeypatch) as c:
            c.app.state.settings.ollama_base_url = f"http://127.0.0.1:{srv.server_address[1]}"
            c.app.state.registry.set_available_models(["qwen3:14b"])
            assert c.get("/api/schedules").json() == {"tasks": [], "running": None}
            assert c.post("/api/schedules", json={"title": "x"}).status_code == 400
            r = c.post("/api/schedules", json=tarea())
            assert r.status_code == 201, r.text
            sid = r.json()["id"]
            assert c.patch(f"/api/schedules/{sid}", json={"at": "nope"}).status_code == 400
            assert c.patch("/api/schedules/zzz", json={"title": "y"}).status_code == 404
            ej = c.post(f"/api/schedules/{sid}/run")
            assert ej.status_code == 200 and ej.json()["last_output"] == "Titulares: nada nuevo." and ej.json()["last_status"] == "ok"
            assert "tools" not in vistos[0] and "unattended" in vistos[0]["messages"][0]["content"]
            assert vistos[0]["messages"][1]["content"] == "Resume las noticias"
            assert c.delete(f"/api/schedules/{sid}").status_code == 200
            assert c.delete(f"/api/schedules/{sid}").status_code == 404
            assert c.post("/api/schedules/zzz/run").status_code == 404
            c.app.state.registry.set_available_models([])
            sid2 = c.post("/api/schedules", json=tarea()).json()["id"]
            assert c.post(f"/api/schedules/{sid2}/run").status_code == 409
    finally:
        srv.shutdown()
