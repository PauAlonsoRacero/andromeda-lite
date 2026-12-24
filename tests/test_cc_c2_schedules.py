"""CC-12 · programaciones locales: tras una noche suspendido no se lanzan N ejecuciones; políticas de lo perdido, caducidad, tope y estado."""
import asyncio
import logging
from datetime import datetime, timedelta

import pytest

from app.core import schedules as sch
from app.core.schedules import Scheduler, ScheduleError, ScheduleStore

logging.disable(logging.CRITICAL)
LUN = datetime(2026, 10, 19, 22, 0)


def t(**k):
    b = {"title": "x", "prompt": "p", "kind": "interval", "every_min": 15}
    b.update(k)
    return b


def _run(st, ahora):
    vistos = []

    async def runner(task):
        vistos.append(task["id"])
        return "ok"
    n = asyncio.run(Scheduler(st, runner, clock=lambda: ahora).tick())
    return n, vistos


def test_noche_suspendida_con_intervalo_de_15_min_se_ejecuta_a_lo_sumo_una_vez(tmp_path):
    st = ScheduleStore(tmp_path / "s.db")
    a = st.create(t(), LUN)
    amanecer = LUN + timedelta(hours=8)                                 # 32 ocurrencias perdidas
    n, vistos = _run(st, amanecer)
    assert n == 1 and vistos == [a["id"]]                               # una vez, no 32
    assert st.get(a["id"])["next_run"] == (amanecer + timedelta(minutes=15)).isoformat()
    assert _run(st, amanecer)[0] == 0                                   # y la siguiente se cuenta desde ahora


def test_skip_late_no_ejecuta_lo_perdido_y_lo_cuenta(tmp_path):
    st = ScheduleStore(tmp_path / "s.db")
    a = st.create(t(missed="skip_late"), LUN)
    amanecer = LUN + timedelta(hours=8)
    n, _ = _run(st, amanecer)
    g = st.get(a["id"])
    assert n == 0 and g["last_status"] == "skipped_missed" and g["missed_count"] == 31 and g["last_run"] is None
    assert g["next_run"] == (amanecer + timedelta(minutes=15)).isoformat()
    n, _ = _run(st, amanecer + timedelta(minutes=16))                   # y funciona con normalidad después
    assert n == 1


def test_propose_no_ejecuta_y_deja_la_propuesta_visible(tmp_path):
    st = ScheduleStore(tmp_path / "s.db")
    a = st.create(t(kind="daily", at="23:00", missed="propose"), LUN)
    n, _ = _run(st, LUN + timedelta(days=1, hours=5))
    g = st.get(a["id"])
    assert n == 0 and g["last_status"] == "missed" and "ejecútala ahora" in g["last_output"]
    assert sch.public_state(g, LUN + timedelta(days=1, hours=5)) == "missed"


def test_un_retraso_pequeno_si_se_ejecuta_con_cualquier_politica(tmp_path):
    st = ScheduleStore(tmp_path / "s.db")
    a = st.create(t(missed="skip_late"), LUN)
    assert _run(st, LUN + timedelta(minutes=15 + sch.MISSED_GRACE_MIN - 1))[0] == 1


def test_caducidad_apaga_y_lo_dice(tmp_path):
    st = ScheduleStore(tmp_path / "s.db")
    a = st.create(t(expires_days=30), LUN)
    assert a["expires_at"] == (LUN + timedelta(days=30)).isoformat()
    assert sch.public_state(st.get(a["id"]), LUN + timedelta(days=29, hours=12)) == "expiring"
    n, _ = _run(st, LUN + timedelta(days=31))
    g = st.get(a["id"])
    assert n == 0 and g["enabled"] is False and g["last_status"] == "expired" and sch.public_state(g, LUN + timedelta(days=31)) == "expired"
    with pytest.raises(ScheduleError):
        st.create(t(expires_days=0), LUN)
    with pytest.raises(ScheduleError):
        st.create(t(expires_days=400), LUN)


def test_limites_declarados_y_politica_invalida(tmp_path):
    lim = sch.limits()
    assert lim["max_tasks"] == 20 and lim["jitter"] is False and lim["sequential"] and "skip_late" in lim["missed_policies"]
    with pytest.raises(ScheduleError):
        ScheduleStore(tmp_path / "s.db").create(t(missed="siempre"), LUN)


def test_ruta_lista_estado_y_limites(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        r = c.post("/api/schedules", json=t(missed="propose", expires_days=7))
        assert r.status_code == 201
        d = c.get("/api/schedules").json()
        assert c.get("/api/schedules/limits").json()["max_tasks"] == 20 and d["tasks"][0]["state"] in ("active", "expiring") and d["tasks"][0]["missed"] == "propose"
