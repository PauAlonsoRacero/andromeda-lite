"""«Tu resumen»: recuentos locales de la actividad (sin modelo)."""
from datetime import date, datetime, timezone

import pytest

from app.chats.store import CHAT_MIGRATIONS, ChatStore
from app.migrations.runner import run_migrations
from app.insights.recap import longest_streak, recap

NOW = datetime(2026, 10, 20, 12, 0, tzinfo=timezone.utc)


def make_store(path):
    assert run_migrations(path, CHAT_MIGRATIONS, backup_root=path.parent / "bk").ok
    return ChatStore(path)


def conv(cid, title, msgs):
    return {"id": cid, "title": title, "createdAt": msgs[0][1], "updatedAt": msgs[-1][1],
            "messages": [{"id": f"{cid}-{i}", "role": r, "content": c, "timestamp": ts, **({"metadata": {"model_used": m}} if m else {})}
                         for i, (r, ts, c, m) in enumerate([(a, b, c, d) for a, b, c, d in msgs])]}


@pytest.fixture
def store(tmp_path):
    cs = make_store(tmp_path / "chats.db")
    cs.upsert_conversation(conv("a", "Docker", [
        ("user", "2026-10-19T23:30:00Z", "Cómo configuro docker compose para postgres", None),
        ("assistant", "2026-10-19T23:30:05Z", "Así", "qwen3:8b"),
        ("user", "2026-10-20T08:00:00Z", "docker compose falla con postgres", None),
        ("assistant", "2026-10-20T08:00:09Z", "Prueba", "qwen3:8b")]))
    cs.upsert_conversation(conv("b", "Viejo", [("user", "2026-01-01T10:00:00Z", "mensaje antiguo fuera del rango", None)]))
    cs.upsert_conversation(conv("c", "Otro", [("user", "2026-10-10T10:00:00Z", "hola", None), ("assistant", "2026-10-10T10:00:01Z", "ok", "llama3.2:3b")]))
    return cs


def test_recuentos_basicos(store):
    r = recap(store, "30d", 0, NOW)
    assert r["messages"] == {"user": 3, "assistant": 3} and r["conversations"] == 2        # la de enero queda fuera
    assert r["active_days"] == 3 and r["longest_streak"] == 2
    assert r["models"][0] == {"model": "qwen3:8b", "n": 2}
    assert r["top_conversations"][0]["title"] == "Docker" and r["top_conversations"][0]["n"] == 4
    assert [t["term"] for t in r["top_terms"][:3]] == ["docker", "compose", "postgres"] and len(r["per_day"]) == 30


def test_rango_corto_y_365(store):
    assert recap(store, "7d", 0, NOW)["conversations"] == 1
    r = recap(store, "365d", 0, NOW)
    assert r["conversations"] == 3 and len(r["per_day"]) == 90          # la serie diaria se limita a 90 puntos


def test_zona_horaria_cambia_el_dia_y_la_hora(store):
    utc = recap(store, "7d", 0, NOW)
    madrid = recap(store, "7d", -120, NOW)                              # UTC+2 → getTimezoneOffset() = -120
    d = {x["date"]: x["n"] for x in madrid["per_day"]}
    assert d["2026-10-20"] == 4 and d["2026-10-19"] == 0                # 23:30Z del 19 es 01:30 del 20 en Madrid
    assert madrid["per_hour"][1] == 1 and utc["per_hour"][23] == 1 and madrid["per_hour"][10] == 1


def test_sin_datos_no_inventa(tmp_path):
    r = recap(make_store(tmp_path / "v.db"), "30d", 0, NOW)
    assert r["messages"] == {"user": 0, "assistant": 0} and r["busiest_day"] is None and r["avg_user_chars"] == 0 and r["top_terms"] == []


def test_rango_invalido(store):
    with pytest.raises(ValueError):
        recap(store, "1y", 0, NOW)


def test_racha():
    assert longest_streak({date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 4)}) == 2 and longest_streak(set()) == 0


def test_ruta_http(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    with _client(tmp_path, monkeypatch) as c:
        j = c.get("/api/metrics/recap?range=7d&tz_offset_min=-120").json()
        assert j["range"] == "7d" and j["messages"] == {"user": 0, "assistant": 0}
        assert c.get("/api/metrics/recap?range=zz").status_code == 400
