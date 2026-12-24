"""P68: reloj controlado — cambio de hora, suspensión, reinicio, duplicados, error, desactivación, revocación y que una
tarea que escribe no se reintente sola."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.core import schedules as sc


@pytest.fixture
def store(tmp_path):
    return sc.ScheduleStore(tmp_path / "s.db")


def tarea(**kw):
    return {"title": "t", "prompt": "hola", "kind": "daily", "at": "09:00", **kw}


def test_zona_horaria_y_cambio_de_hora_adelanto():
    # 29-mar-2026: en Madrid las 02:00 pasan a 03:00 → las 02:30 NO existen ese día
    from zoneinfo import ZoneInfo
    z = ZoneInfo("Europe/Madrid")
    now = datetime(2026, 3, 28, 12, 0, tzinfo=z)
    t = {"kind": "daily", "at": "02:30", "tz": "Europe/Madrid", "days": []}
    n1 = sc.next_run(t, now)
    n2 = sc.next_run(t, n1)
    assert (n1.astimezone(z).hour, n1.astimezone(z).minute, n1.astimezone(z).day) == (3, 30, 29)   # se desplaza el hueco
    assert n2.astimezone(z).hour == 2 and n2.astimezone(z).minute == 30               # al día siguiente, normal


def test_cambio_de_hora_retraso_una_sola_vez():
    from zoneinfo import ZoneInfo
    z = ZoneInfo("Europe/Madrid")
    now = datetime(2026, 10, 24, 12, 0, tzinfo=z)                                     # 25-oct: 02:30 ocurre dos veces
    t = {"kind": "daily", "at": "02:30", "tz": "Europe/Madrid", "days": []}
    n1 = sc.next_run(t, now)
    n2 = sc.next_run(t, n1)
    assert (n2 - n1) > timedelta(hours=20)                                            # no se ejecuta dos veces esa noche


def test_zona_no_valida(store):
    with pytest.raises(sc.ScheduleError):
        store.create(tarea(tz="Marte/Olympus"), datetime(2026, 11, 10, 8, 0))


def test_ocurrencia_no_se_duplica_tras_reinicio(store):
    now = datetime(2026, 11, 10, 9, 0, 5)
    t = store.create(tarea(), now - timedelta(hours=1))
    corridas = []

    async def runner(task):
        corridas.append(task["id"])
        return "ok"
    s1 = sc.Scheduler(store, runner, clock=lambda: now)
    t = store.get(t["id"])
    asyncio.run(s1.run_task(t))
    asyncio.run(sc.Scheduler(store, runner, clock=lambda: now).run_task(t))           # «otro proceso» con la misma vista
    assert corridas == [t["id"]]


def test_suspension_una_sola_vez_y_politica_de_perdidas(store):
    t = store.create(tarea(missed="run_once"), datetime(2026, 11, 8, 8, 0))
    u = store.create(tarea(title="u"), datetime(2026, 11, 8, 8, 0))
    despertar = datetime(2026, 11, 10, 15, 0)
    store.realign(despertar)
    assert datetime.fromisoformat(store.get(t["id"])["next_run"]) == despertar          # run_once: una vez al volver
    assert datetime.fromisoformat(store.get(u["id"])["next_run"]) > despertar           # skip: la siguiente normal


def test_editar_sube_version_y_revoca_concesion(store):
    now = datetime(2026, 11, 10, 8, 0)
    t = store.create(tarea(tools="act"), now)
    store.grant(t["id"], 30, now)
    assert store.get(t["id"])["grant_until"]
    t2 = store.update(t["id"], {"prompt": "otra cosa"}, now)
    assert t2["version"] == 2 and t2["grant_until"] is None
    t3 = store.update(t["id"], {"title": "solo título"}, now)
    assert t3["version"] == 2


def test_tarea_que_escribe_no_se_reintenta_sola(store):
    now = datetime(2026, 11, 10, 9, 0, 5)
    a = store.create(tarea(tools="act"), now - timedelta(hours=1))
    r = store.create(tarea(title="lee", tools="read"), now - timedelta(hours=1))

    async def falla(task):
        raise RuntimeError("se cayó a mitad")
    s = sc.Scheduler(store, falla, clock=lambda: now)
    asyncio.run(s.run_task(store.get(a["id"])))
    asyncio.run(s.run_task(store.get(r["id"])))
    assert store.get(a["id"])["last_status"] == "error" and store.get(a["id"])["attempts"] == 0
    assert store.get(r["id"])["last_status"] == "retrying"


def test_desactivada_no_vence(store):
    now = datetime(2026, 11, 10, 9, 0, 5)
    t = store.create(tarea(enabled=False), now - timedelta(hours=1))
    assert t["next_run"] is None and store.due(now) == []


def test_sin_solapamiento():
    st = type("S", (), {"claim": lambda self, t: "x", "get": lambda self, i: None})()
    s = sc.Scheduler(st, None, clock=datetime.now)
    s.running = "otra"
    assert asyncio.run(s.run_task({"id": "t"})) == {"id": "t"}
