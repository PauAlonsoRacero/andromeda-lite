"""Tareas de vigilancia (1.3): ventana horaria, reintentos con espera creciente y ejecución única tras suspender."""
import asyncio
import logging
from datetime import datetime, timedelta

import pytest

from app.core.schedules import (MAX_RETRIES, RETRY_DELAYS_MIN, Scheduler, ScheduleError, ScheduleStore, in_window,
                                next_window_start, validate)

logging.disable(logging.CRITICAL)
T0 = datetime(2026, 10, 19, 10, 0)


def base(**k):
    d = {"title": "Vigía", "prompt": "Comprueba algo", "kind": "interval", "every_min": 15}
    d.update(k)
    return d


def test_validacion_ventana():
    assert validate(base(window_from="09:00", window_to="18:00"))["window_from"] == "09:00"
    assert validate(base())["window_from"] is None
    for m in (base(window_from="09:00"), base(window_to="18:00"), base(window_from="09:00", window_to="09:00"),
              base(window_from="9:00", window_to="18:00"), base(window_from="09:00", window_to=5)):
        with pytest.raises(ScheduleError):
            validate(m)


def test_in_window_incluye_ventana_nocturna():
    t = {"window_from": "09:00", "window_to": "18:00"}
    assert in_window(t, T0) and not in_window(t, T0.replace(hour=18)) and not in_window(t, T0.replace(hour=7))
    n = {"window_from": "22:00", "window_to": "06:00"}
    assert in_window(n, T0.replace(hour=23)) and in_window(n, T0.replace(hour=3)) and not in_window(n, T0)
    assert in_window({}, T0)
    assert next_window_start(t, T0.replace(hour=19)) == datetime(2026, 10, 20, 9, 0)
    assert next_window_start(t, T0.replace(hour=7)) == datetime(2026, 10, 19, 9, 0)


def test_fuera_de_ventana_no_se_ejecuta_y_se_aplaza(tmp_path):
    st = ScheduleStore(tmp_path / "s.db")
    t = st.create(base(window_from="09:00", window_to="12:00"), T0.replace(hour=8))
    noche = T0.replace(hour=20)
    assert st.due(noche + timedelta(hours=1)) == []                       # vencida pero fuera de ventana
    assert datetime.fromisoformat(st.get(t["id"])["next_run"]) == datetime(2026, 10, 20, 9, 0)
    assert [x["id"] for x in st.due(datetime(2026, 10, 20, 9, 5))] == [t["id"]]


def test_reintentos_con_espera_creciente_y_tope(tmp_path):
    st = ScheduleStore(tmp_path / "s.db")
    t = st.create(base(), T0)
    ahora = [T0 + timedelta(minutes=15)]
    llamadas = []

    async def falla(task):
        llamadas.append(ahora[0])
        raise RuntimeError("Ollama caído")
    s = Scheduler(st, falla, clock=lambda: ahora[0])
    asyncio.run(s.tick())
    a = st.get(t["id"])
    assert a["last_status"] == "retrying" and a["attempts"] == 1 and "Ollama caído" in a["last_output"] and a["last_run"] is None
    assert datetime.fromisoformat(a["next_run"]) == ahora[0] + timedelta(minutes=RETRY_DELAYS_MIN[0])
    assert asyncio.run(s.tick()) == 0                                     # antes de la espera no se repite (nada de ráfagas)
    ahora[0] += timedelta(minutes=RETRY_DELAYS_MIN[0])
    asyncio.run(s.tick())
    assert st.get(t["id"])["attempts"] == 2
    ahora[0] += timedelta(minutes=RETRY_DELAYS_MIN[1])
    asyncio.run(s.tick())
    final = st.get(t["id"])
    assert len(llamadas) == MAX_RETRIES + 1                               # 1 intento + 2 reintentos, ni uno más
    assert final["last_status"] == "error" and final["attempts"] == 0 and final["last_run"]
    assert datetime.fromisoformat(final["next_run"]) > ahora[0]           # vuelve a su ritmo normal


def test_un_exito_tras_fallar_reinicia_los_intentos(tmp_path):
    st = ScheduleStore(tmp_path / "s.db")
    t = st.create(base(), T0)
    ahora = [T0 + timedelta(minutes=15)]
    estado = {"falla": True}

    async def runner(task):
        if estado["falla"]:
            raise RuntimeError("x")
        return "listo"
    s = Scheduler(st, runner, clock=lambda: ahora[0])
    asyncio.run(s.tick())
    estado["falla"] = False
    ahora[0] += timedelta(minutes=5)
    asyncio.run(s.tick())
    r = st.get(t["id"])
    assert r["last_status"] == "ok" and r["attempts"] == 0 and r["last_output"] == "listo"


def test_tras_suspender_se_ejecuta_una_sola_vez(tmp_path):
    st = ScheduleStore(tmp_path / "s.db")
    t = st.create(base(every_min=15), T0)
    despues = T0 + timedelta(days=3)                                      # el equipo estuvo 3 días suspendido
    veces = []

    async def runner(task):
        veces.append(1)
        return "ok"
    s = Scheduler(st, runner, clock=lambda: despues)
    assert asyncio.run(s.tick()) == 1 and asyncio.run(s.tick()) == 0 and len(veces) == 1
    assert datetime.fromisoformat(st.get(t["id"])["next_run"]) == despues + timedelta(minutes=15)


def test_reintento_pendiente_sobrevive_al_reinicio(tmp_path):
    st = ScheduleStore(tmp_path / "s.db")
    t = st.create(base(), T0)
    st.defer(t["id"], status="error", output="x", ms=1, now=T0, delay_min=5)
    st.realign(T0 + timedelta(hours=2))
    assert st.get(t["id"])["attempts"] == 1
    assert [x["id"] for x in st.due(T0 + timedelta(hours=2))] == [t["id"]]          # se ejecuta una vez, no se pierde


def test_base_anterior_se_migra(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.execute("""CREATE TABLE schedules(id TEXT PRIMARY KEY, title TEXT NOT NULL, prompt TEXT NOT NULL, kind TEXT NOT NULL, at TEXT,
        days TEXT NOT NULL DEFAULT '[]', every_min INTEGER, enabled INTEGER NOT NULL DEFAULT 1, model TEXT, next_run TEXT, last_run TEXT,
        last_status TEXT, last_output TEXT, last_ms INTEGER, created_at TEXT NOT NULL)""")
    c.execute("INSERT INTO schedules(id,title,prompt,kind,every_min,created_at) VALUES('a','t','p','interval',30,'2026-01-01T00:00:00')")
    c.commit(); c.close()
    st = ScheduleStore(db)
    t = st.get("a")
    assert t["attempts"] == 0 and t["window_from"] is None
    assert st.update("a", {"window_from": "08:00", "window_to": "20:00"}, T0)["window_to"] == "20:00"
