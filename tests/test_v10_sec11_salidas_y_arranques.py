"""SEC-11 (Plan Maestro v10, G-042/G-043): lo que la app hace sola coincide con lo que promete.

Decisión de producto (docs/dev/adr-sec11-arranques.md):
- El modelo de embeddings NO se descarga sin consentimiento (ajuste apagado de serie o botón «Descargar modelo»).
- `ollama serve` lo lanza solo la app de escritorio y solo con el ajuste «Arrancar Ollama» (de serie activado: es local).
- «Sin red» / red apagada: ninguna descarga, ni con consentimiento.
"""
import asyncio
import ipaddress
import socket
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent


def _externa(addr) -> bool:
    if not isinstance(addr, tuple) or not addr:
        return False                                          # sockets unix
    host = str(addr[0])
    try:
        return not ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host not in ("localhost",)


@pytest.fixture
def guardian_red(monkeypatch):
    """Registra (y corta) cualquier conexión que no sea a loopback."""
    vistas = []
    original = socket.socket.connect

    def _connect(self, addr):
        if _externa(addr):
            vistas.append(addr)
            raise OSError("guardián SEC-11: conexión externa bloqueada")
        return original(self, addr)
    monkeypatch.setattr(socket.socket, "connect", _connect)
    return vistas


def test_arranque_completo_sin_conexiones_externas(guardian_red, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        assert c.get("/api/health").status_code in (200, 503)
    assert guardian_red == [], f"conexiones externas al arrancar: {guardian_red}"


class _Resp:
    def __init__(self, data):
        self._d = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._d


class _FakeClient:
    """Ollama local con NINGÚN modelo de embeddings instalado."""
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, timeout=None):
        return _Resp({"models": [{"name": "qwen3:8b"}]})


@pytest.fixture
def ollama_sin_embeddings(monkeypatch, tmp_path):
    from app.core import netpolicy
    from app.memory import semantic_setup as ss
    descargas = []

    async def _url(u):
        return "http://127.0.0.1:11434"

    async def _descargar(client, url):
        descargas.append(url)
    import app.ollama_resolver as r
    monkeypatch.setattr(r, "resolve_ollama_url", _url)
    monkeypatch.setattr(ss.httpx, "AsyncClient", _FakeClient)
    monkeypatch.setattr(ss, "_descargar", _descargar)
    monkeypatch.setattr(netpolicy.policy, "_forced_offline", None)
    netpolicy.policy.clear()
    ss.STATE.update(status="pending", error="")

    class _Store:
        async def purge(self, f):
            return 0
    settings = type("S", (), {"ollama_base_url": "http://127.0.0.1:11434", "memory_db_path": str(tmp_path / "m.db")})()
    return ss, settings, _Store(), descargas


def test_sin_consentimiento_no_se_descarga_nada(ollama_sin_embeddings):
    ss, settings, store, descargas = ollama_sin_embeddings
    asyncio.run(ss.ensure_semantic_memory(settings, store, intentos=1, espera_s=0))
    assert descargas == [] and ss.STATE["status"] == "needs_consent"
    from app.core.netpolicy import policy
    assert policy.log(50) == []                                  # ni siquiera se anotó un intento de salida


def test_con_consentimiento_descarga_y_queda_en_el_panel_de_red(ollama_sin_embeddings):
    ss, settings, store, descargas = ollama_sin_embeddings
    try:
        asyncio.run(ss.ensure_semantic_memory(settings, store, intentos=1, espera_s=0, consentido=True))
    except Exception:                                            # el almacén de juguete no completa el backfill: da igual
        pass
    from app.core.netpolicy import policy
    assert descargas == ["http://127.0.0.1:11434"]
    assert any(e.get("allowed") and "registry.ollama.ai" in str(e) for e in policy.log(50))


def test_sin_red_ni_con_consentimiento(ollama_sin_embeddings, monkeypatch):
    ss, settings, store, descargas = ollama_sin_embeddings
    from app.core.netpolicy import policy
    monkeypatch.setattr(policy, "_forced_offline", True)
    asyncio.run(ss.ensure_semantic_memory(settings, store, intentos=1, espera_s=0, consentido=True))
    assert descargas == [] and ss.STATE["status"] == "offline"


@pytest.mark.asyncio
async def test_endpoint_de_descarga_exige_confirmacion_y_respeta_sin_red(app_client, monkeypatch):
    from app.core.netpolicy import policy
    assert (await app_client.post("/api/memory/semantic/download", json={})).status_code == 400
    monkeypatch.setattr(policy, "_forced_offline", True)
    r = await app_client.post("/api/memory/semantic/download", json={"confirm": True})
    assert r.status_code == 409 and r.json()["error_key"] == "err.offline_mode"


def test_defaults_de_los_ajustes():
    from app.core.flags import _DEFAULTS
    assert _DEFAULTS["andromeda_embed_auto_download"] is False
    assert _DEFAULTS["andromeda_ollama_autostart"] is True
    js = (RAIZ / "frontend/src/stores/settings.js").read_text(encoding="utf-8")
    assert "persisted('andromeda_embed_auto_download', false)" in js
    assert "persisted('andromeda_ollama_autostart', true)" in js


def test_wake_ollama_respeta_el_ajuste(monkeypatch):
    import importlib
    import sys
    sys.path.insert(0, str(RAIZ))
    desktop = importlib.import_module("desktop")
    lanzados = []
    monkeypatch.setattr(desktop, "ollama_autostart_allowed", lambda: False)
    import subprocess
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: lanzados.append(a))
    import urllib.request

    def _no(*a, **k):
        raise OSError("sin ollama")
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", _no)
    desktop.wake_ollama()
    assert lanzados == []


def test_la_promesa_publica_dice_lo_que_hace():
    sec = (RAIZ / "SECURITY.md").read_text(encoding="utf-8")
    assert "no se descarga sin tu permiso" in sec and "Arrancar Ollama al abrir Andromeda" in sec
