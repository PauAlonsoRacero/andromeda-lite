"""W1-1 — adaptador real de decide() sobre OllamaAdapter, con el servidor falso (sin Ollama ni modelo)."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from ad4_fake_backend import Fake  # noqa: E402

from app.core import backend_caps, decide as D  # noqa: E402
from app.core.decide_adapter import DecideDeshabilitado, make_decider  # noqa: E402


@pytest.fixture(autouse=True)
def datos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ANDROMEDA_AD4_DECIDE", raising=False)


@pytest.fixture
def fake():
    made = []

    def mk(**kw):
        f = Fake(**kw).start()
        made.append(f)
        return f
    yield mk
    for f in made:
        f.stop()


def run(c):
    return asyncio.run(c)


def _sonda(logprobs_ok: bool):
    backend_caps.save_result("ollama", "m1", "0.13.0", {"logprobs": {"available": logprobs_ok, "reason": None if logprobs_ok else "x"}})


def test_apagado_por_defecto(fake):
    d = make_decider("m1", base_url=fake().url)
    with pytest.raises(DecideDeshabilitado):
        run(d.decidir("e", "q", ["x", "y"], "bajo"))


def test_con_logprobs_elige_por_argmax_y_pide_un_token(fake, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_AD4_DECIDE", "1")
    f = fake()
    _sonda(True)
    r = run(make_decider("m1", base_url=f.url).decidir("e", "q", ["x", "y"], "bajo"))
    assert r["opcion"] == "x" and r["fuente"] == "logprobs"
    assert r["calibrada"] is False and r["concede_permisos"] is False       # sin temperatura guardada y falta la etiqueta C
    assert set(r["probabilidades"]) == {"x", "y"} and abs(sum(r["probabilidades"].values()) - 1) < 1e-3
    body = next(b for p, b in f.requests if p == "POST /api/chat")
    assert body["logprobs"] is True and body["top_logprobs"] == D.TOP_LOGPROBS and body["options"]["num_predict"] == 1
    assert body["options"]["temperature"] == 0


def test_sin_logprobs_declarados_no_los_pide_y_cae_a_estructurada(fake, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_AD4_DECIDE", "1")
    f = fake()
    _sonda(False)
    r = run(make_decider("m1", base_url=f.url).decidir("e", "q", ["x", "y"], "bajo"))
    assert r["fuente"] == "estructurada" and r["calibrada"] is False and r["probabilidades"] == {}
    assert "logprobs" in r["motivo_sin_calibrar"]
    posts = [b for p, b in f.requests if p == "POST /api/chat"]
    assert len(posts) == 1 and "logprobs" not in posts[0] and posts[0]["format"]["properties"]["etiqueta"]["enum"] == ["A", "B", "C"]


def test_sin_sonda_guardada_es_sin_calibrar(fake, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_AD4_DECIDE", "1")
    r = run(make_decider("m1", base_url=fake().url).decidir("e", "q", ["x", "y"], "bajo"))
    assert r["calibrada"] is False and r["fuente"] == "estructurada"


def test_permisos_siguen_prohibidos(fake, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_AD4_DECIDE", "1")
    with pytest.raises(D.DecisionProhibida):
        run(make_decider("m1", base_url=fake().url).decidir("e", "q", ["x", "y"], "permisos"))


def test_servidor_caido_degrada_sin_lanzar(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_AD4_DECIDE", "1")
    _sonda(True)
    r = run(make_decider("m1", base_url="http://127.0.0.1:1", timeout=2).decidir("e", "q", ["x", "y"], "bajo"))
    assert r["opcion"] == D.NINGUNA and r["calibrada"] is False
