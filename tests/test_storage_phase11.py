"""Panel Almacenamiento (1.4): desglose por categorías, límites de las acciones que borran y carpetas permitidas."""
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core import storage_report as sr


def _mk(p: Path, n: int, age: float = 0):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * n)
    if age:
        t = time.time() - age
        os.utime(p, (t, t))


def test_data_report_clasifica_y_no_sigue_enlaces(tmp_path):
    _mk(tmp_path / "chats.db", 100); _mk(tmp_path / "chats.db-wal", 20); _mk(tmp_path / "memory.db", 50)
    _mk(tmp_path / "versions" / "a" / "x", 300); _mk(tmp_path / "backups" / "andromeda-1.zip", 700); _mk(tmp_path / "raro.bin", 9)
    fuera = tmp_path.parent / (tmp_path.name + "_fuera"); _mk(fuera / "enorme", 10_000)
    try:
        (tmp_path / "enlace").symlink_to(fuera, target_is_directory=True)
    except OSError:
        pytest.skip("sin enlaces simbólicos")
    c = sr.data_report(tmp_path)["categories"]
    assert c["conversations"] == 120 and c["memory"] == 50 and c["versions"] == 300 and c["backups"] == 700 and c["other"] == 9
    assert sum(c.values()) < 10_000                      # el enlace no cuenta


def test_workspace_separa_la_papelera(tmp_path):
    _mk(tmp_path / "a.txt", 10); _mk(tmp_path / ".andromeda_trash" / "20260101__b.txt", 40)
    r = sr.workspace_report(tmp_path)
    assert r["bytes"] == 10 and r["trash_bytes"] == 40 and r["files"] == 1 and r["trash_files"] == 1


def test_prune_backups_conserva_las_recientes_y_no_toca_otros_nombres(tmp_path):
    for i in range(8):
        _mk(tmp_path / f"andromeda-2026-{i}.zip", 10, age=1000 - i * 10)
    for i in range(4):
        _mk(tmp_path / f"andromeda-pre-restauracion-{i}.zip", 5, age=500 - i * 10)
    _mk(tmp_path / "notas.zip", 7); _mk(tmp_path / "andromeda-no.txt", 7)
    r = sr.prune_backups(tmp_path, keep=3, keep_pre=1)
    assert r["removed"] == 5 + 3
    left = sorted(p.name for p in tmp_path.iterdir())
    assert "notas.zip" in left and "andromeda-no.txt" in left
    assert len([n for n in left if "pre-restauracion" in n]) == 1 and len([n for n in left if n.startswith("andromeda-2026")]) == 3
    assert "andromeda-2026-7.zip" in left                # la más reciente sigue


def test_empty_trash_solo_vacia_la_papelera(tmp_path):
    _mk(tmp_path / "keep.txt", 10); _mk(tmp_path / ".andromeda_trash" / "x" / "y", 30)
    r = sr.empty_trash(tmp_path)
    assert r["bytes_freed"] == 30 and (tmp_path / "keep.txt").exists() and (tmp_path / ".andromeda_trash").is_dir()
    assert not any((tmp_path / ".andromeda_trash").iterdir())


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "data")); monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_ENVIRONMENT", "test"); monkeypatch.setenv("ANDROMEDA_RATE_LIMIT", "0")
    monkeypatch.setenv("ANDROMEDA_SECRETS_BACKEND", "file")
    (tmp_path / "ws").mkdir()
    from app import create_app
    with TestClient(create_app()) as c:
        yield c


def test_rutas(client, monkeypatch):
    r = client.get("/api/storage/report")
    assert r.status_code == 200
    j = r.json()
    assert {"data_dir", "workspace_dir", "data", "workspace", "models", "disk", "backups"} <= set(j)
    assert client.post("/api/storage/empty-trash", json={}).status_code == 400          # sin confirmar no borra
    assert client.post("/api/storage/empty-trash", json={"confirm": True}).status_code == 200
    assert client.post("/api/storage/open-folder", json={"which": "../../etc"}).status_code == 400   # nunca una ruta del cliente
    assert client.post("/api/storage/prune-backups", json={"keep": 3}).json()["success"] is True
    import app.core.storage_report as m
    llamadas = []
    monkeypatch.setattr(m, "open_in_file_manager", lambda p: llamadas.append(p) or True)
    assert client.post("/api/storage/open-folder", json={"which": "data"}).json()["opened"] is True and len(llamadas) == 1


# ── Borrar un modelo LLM que no se usa ────────────────────────────────────────
class _FakeOllama:
    llamadas: list = []
    tags = {"models": [{"name": "llama3:8b", "size": 4_700_000_000}, {"name": "qwen:1b", "size": 900_000_000}]}
    delete_status = 200

    def __init__(self, *a, **k): ...
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False

    async def get(self, url, **k):
        import httpx
        return httpx.Response(200, json=self.tags, request=httpx.Request("GET", url))

    async def request(self, method, url, json=None, **k):
        import httpx
        _FakeOllama.llamadas.append((method, url, json))
        return httpx.Response(self.delete_status, json={}, request=httpx.Request(method, url))


@pytest.fixture
def cliente(monkeypatch):
    from types import SimpleNamespace

    from fastapi import FastAPI

    from app.routes import storage as st
    _FakeOllama.llamadas, _FakeOllama.delete_status = [], 200
    monkeypatch.setattr(st.httpx, "AsyncClient", _FakeOllama)
    app = FastAPI()
    app.state.settings = SimpleNamespace(ollama_base_url="http://ollama:11434")
    app.include_router(st.router)
    return TestClient(app)


def test_borrar_modelo_pide_confirmacion_y_nombre(cliente):
    assert cliente.post("/api/storage/delete-model", json={"name": "llama3:8b"}).status_code == 400
    assert cliente.post("/api/storage/delete-model", json={"confirm": True}).status_code == 400
    assert _FakeOllama.llamadas == []


def test_borrar_modelo_solo_si_esta_instalado(cliente):
    r = cliente.post("/api/storage/delete-model", json={"name": "../../etc/passwd", "confirm": True})
    assert r.status_code == 404 and _FakeOllama.llamadas == []


def test_borrar_modelo_llama_a_ollama_y_devuelve_el_espacio(cliente):
    r = cliente.post("/api/storage/delete-model", json={"name": "llama3:8b", "confirm": True})
    assert r.status_code == 200 and r.json() == {"deleted": "llama3:8b", "bytes_freed": 4_700_000_000}
    assert _FakeOllama.llamadas == [("DELETE", "http://ollama:11434/api/delete", {"model": "llama3:8b"})]


def test_borrar_modelo_si_ollama_falla_no_dice_que_lo_borro(cliente):
    _FakeOllama.delete_status = 500
    assert cliente.post("/api/storage/delete-model", json={"name": "qwen:1b", "confirm": True}).status_code == 502
