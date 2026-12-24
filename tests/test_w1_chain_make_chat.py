"""W1-2 — cadena de respaldo (ANDROMEDA_BACKEND_CHAIN=1) a través de ollama_chat.make_chat: primario caído → responde el siguiente."""
from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from ad4_fake_backend import Fake  # noqa: E402

from app.agent.ollama_chat import make_chat  # noqa: E402
from app.core import backend_chain, backend_iface, backend_probes, backend_profiles  # noqa: E402

DEAD = "http://127.0.0.1:1"
CFG = backend_probes.ProbeConfig(ctx_tokens=300, timeout_s=15, prefix_words=120)


@pytest.fixture(autouse=True)
def datos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ANDROMEDA_BACKEND_CHAIN", raising=False)
    backend_chain.reset()


@pytest.fixture
def respaldo():
    f = Fake(mode="openai").start()
    p, _ = backend_profiles.save_profile({"id": "llama", "kind": "openai_compat", "base_url": f.url})
    asyncio.run(backend_probes.run_battery(backend_iface.build(p), "m1", CFG, only=["turn"]))
    assert backend_profiles.activate("llama", "m1")[0]
    assert backend_profiles.set_chain_order(["ollama", "llama"])[0]
    yield f
    f.stop()


def _msgs():
    return [{"role": "user", "content": "hola"}]


def test_apagado_por_defecto_el_primario_caido_propaga_el_error(respaldo):
    chat = make_chat(DEAD, "m1", timeout=3.0)
    assert not hasattr(chat, "__self__") or not isinstance(chat.__self__, backend_chain.BackendChain)
    with pytest.raises(Exception):
        asyncio.run(chat(_msgs(), {}))


def test_primario_caido_responde_el_siguiente_y_status_lo_muestra(respaldo, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_BACKEND_CHAIN", "1")
    chat = make_chat(DEAD, "m1", timeout=3.0)
    ch = chat.__self__
    assert isinstance(ch, backend_chain.BackendChain) and [e[0] for e in ch.entries] == ["ollama", "llama"]
    r = asyncio.run(chat(_msgs(), {}))
    assert r.content == "OK" and r.usage["backend_id"] == "llama"
    st = ch.status()
    by = {e["id"]: e for e in st["entries"]}
    assert by["ollama"]["state"] == "cooldown" and by["ollama"]["failures"] == 1 and by["ollama"]["last_error"]
    assert by["llama"]["state"] == "ok"
    assert st["last_switch"]["to"] == "llama" and st["last_switch"]["from"] == "ollama"
    # segunda llamada: el primario sigue en enfriamiento, no se reintenta
    r2 = asyncio.run(chat(_msgs(), {}))
    assert r2.usage["backend_id"] == "llama" and ch.status()["entries"][0]["failures"] == 1


def test_sin_respaldos_activos_make_chat_no_cambia(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_BACKEND_CHAIN", "1")
    chat = make_chat(DEAD, "m1", timeout=3.0)
    assert not isinstance(getattr(chat, "__self__", None), backend_chain.BackendChain)


def test_las_rutas_del_agente_construyen_el_chat_con_make_chat():
    """agent/loop.py recibe `chat` ya construido: la ruta del agente lo crea siempre con make_chat (que envuelve la cadena)."""
    src = (Path(__file__).parent.parent / "backend/app/routes/agent.py").read_text(encoding="utf-8")
    assert "from app.agent.ollama_chat import make_chat" in src
    assert re.search(r"chat = make_chat\(base, model, options=_opts(, think_level=_pw)?\)", src)   # 15-dic: + razonamiento por potencia
