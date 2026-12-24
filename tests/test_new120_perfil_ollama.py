"""NEW-120 — el doctor lee el contexto/KV/keep-alive REALES del runner (/api/ps) y avisa; nunca cambia el servidor."""
from datetime import datetime, timedelta, timezone

from app.core import ollama_profile as P

NOW = datetime(2026, 11, 29, 18, 0, tzinfo=timezone.utc)


def _ps(ctx=None, mins=30, name="lfm2.5:24b"):
    e = {"name": name, "size": 10, "size_vram": 10, "expires_at": (NOW + timedelta(minutes=mins)).isoformat()}
    if ctx is not None:
        e["context_length"] = ctx
    return [e]


def _codes(r):
    return {w["code"] for w in r["warnings"]}


def test_config_que_no_llega_al_runner_se_avisa():
    r = P.assess(_ps(4096), model="lfm2.5:24b", requested_ctx=32768, now=NOW.timestamp())
    assert r["effective_ctx"] == 4096 and r["reaches_runner"] is False
    assert {"ctx_not_applied", "agent_ctx_small"} <= _codes(r)


def test_contexto_suficiente_sin_avisos_de_contexto():
    r = P.assess(_ps(65536), model="lfm2.5:24b", requested_ctx=32768, now=NOW.timestamp())
    assert r["reaches_runner"] is True
    assert not ({"ctx_not_applied", "agent_ctx_small"} & _codes(r))


def test_en_chat_no_se_exige_64k():
    r = P.assess(_ps(32768), model="lfm2.5:24b", requested_ctx=32768, mode="chat", now=NOW.timestamp())
    assert "agent_ctx_small" not in _codes(r)


def test_keep_alive_por_defecto_de_otra_app_se_avisa_y_menos_1_no():
    assert "keep_alive_short" in _codes(P.assess(_ps(65536, mins=4), model="lfm2.5:24b", requested_ctx=None, now=NOW.timestamp()))
    assert "keep_alive_short" not in _codes(P.assess(_ps(65536, mins=29), model="lfm2.5:24b", requested_ctx=None, now=NOW.timestamp()))
    lejos = [{"name": "m", "context_length": 65536, "expires_at": "2318-01-01T00:00:00Z"}]   # keep_alive -1
    assert "keep_alive_short" not in _codes(P.assess(lejos, model="m", requested_ctx=None, now=NOW.timestamp()))


def test_kv_q8_se_propone_sin_aplicarse_y_sin_flash_attention_se_avisa():
    r = P.assess(_ps(65536), model="lfm2.5:24b", requested_ctx=None, kv_cache_type=None, now=NOW.timestamp())
    assert r["proposal"]["kv_cache_type"]["value"] == "q8_0" and r["proposal"]["kv_cache_type"]["apply"].startswith("manual")
    r2 = P.assess(_ps(65536), model="lfm2.5:24b", requested_ctx=None, kv_cache_type="q8_0", flash_attention="0", now=NOW.timestamp())
    assert "kv_without_fa" in _codes(r2) and "kv_cache_type" not in r2["proposal"]
    assert "kv_q4" in _codes(P.assess(_ps(65536), model="lfm2.5:24b", requested_ctx=None, kv_cache_type="q4_0", flash_attention="1",
                                      now=NOW.timestamp()))


def test_sin_modelo_cargado_o_sin_dato_no_se_inventa():
    r = P.assess([], model="lfm2.5:24b", requested_ctx=32768)
    assert r["effective_ctx"] is None and _codes(r) == {"no_loaded"}
    r = P.assess(_ps(None), model="lfm2.5:24b", requested_ctx=32768, now=NOW.timestamp())
    assert r["effective_ctx"] is None and "ctx_unknown" in _codes(r) and r["reaches_runner"] is None


def test_el_modulo_no_escribe_ni_lanza_nada():
    src = (P.__file__ and open(P.__file__, encoding="utf-8").read())
    for prohibido in ("subprocess", "os.environ[", "httpx", "open(", "setenv"):
        assert prohibido not in src
