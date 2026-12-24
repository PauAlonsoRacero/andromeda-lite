"""UI-B: la Prueba (selftest) no deja carpetas/worktrees registrados en los datos del usuario y las carpetas que ya no existen
no rompen Code (terminal, archivos, segundo plano): se marcan y se limpian los registros huérfanos de autopruebas."""
import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import create_app
from app.observability import selftest_features as sf
from app.observability.selftest import Skip


class _Async:
    """El escenario usa un cliente asíncrono; aquí delega en TestClient (con su token de sesión)."""
    def __init__(self, c):
        self.c = c

    async def request(self, method, path, json=None, params=None, timeout=None):
        return self.c.request(method, path, json=json, params=params)


def _run_escenario(app, fn):
    with TestClient(app) as c:
        x = type("X", (), {})()
        x.c = _Async(c)
        try:
            return asyncio.run(fn(x))
        except Skip:
            pytest.skip("git no disponible")


@pytest.mark.skipif(not shutil.which("git"), reason="sin git")
def test_selftest_git_no_deja_worktree_ni_carpetas_registradas(monkeypatch, tmp_path):
    data = tmp_path / "data"
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(data))
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setattr(sf.tempfile, "tempdir", str(tmp))
    app = create_app()
    t = _run_escenario(app, sf.git_y_mcp)
    reg = json.loads((data / "code_folders.json").read_text()) if (data / "code_folders.json").exists() else {}
    assert reg == {}, (reg, t.parts)                                   # nada registrado (antes quedaba el worktree zzselftest)
    assert not [p for p in tmp.iterdir() if p.name != "andromeda-no-hooks"], list(tmp.iterdir())   # ni la carpeta temporal ni el worktree «-wt-zzselftest»
    assert any(p.startswith("worktree: quitar=200") for p in t.parts), t.parts


def test_selftest_codigo_no_deja_carpetas(monkeypatch, tmp_path):
    data = tmp_path / "data"
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(data))
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setattr(sf.tempfile, "tempdir", str(tmp))
    _run_escenario(create_app(), sf.codigo)
    reg = json.loads((data / "code_folders.json").read_text()) if (data / "code_folders.json").exists() else {}
    assert reg == {}
    assert not list(tmp.iterdir())


def _ek(r):
    j = r.json()
    return j.get("error_key") or (j.get("detail") or {}).get("error_key") if isinstance(j.get("detail"), dict) or j.get("error_key") else None


def _registra(data: Path, entries: dict):
    data.mkdir(parents=True, exist_ok=True)
    (data / "code_folders.json").write_text(json.dumps(entries), encoding="utf-8")


def test_carpeta_inexistente_se_marca_y_no_da_500(monkeypatch, tmp_path):
    data = tmp_path / "data"
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(data))
    _registra(data, {"abc123abc123": {"path": str(tmp_path / "ya-no-esta"), "name": "ya-no-esta"}})
    with TestClient(create_app()) as c:
        f = c.get("/api/code/folders").json()["folders"]
        assert f[0]["exists"] is False and f[0]["missing"] is True
        for m, u in [("GET", "/api/code/folders/abc123abc123/fs/tree"), ("GET", "/api/code/folders/abc123abc123/git"),
                     ("GET", "/api/code/background?folder=abc123abc123")]:
            r = c.request(m, u)
            assert r.status_code in (200, 404, 410), (u, r.status_code)
            if r.status_code != 200:
                assert _ek(r) == "err.folder_missing", (u, r.text)
        r = c.post("/api/code/terminals", json={"folder": "abc123abc123", "cols": 80, "rows": 24})
        assert r.status_code == 410 and _ek(r) == "err.folder_missing", r.text
        r = c.post("/api/code/folders/abc123abc123/terminal", json={"command": "echo hola"})
        assert r.status_code == 410 and _ek(r) == "err.folder_missing", r.text


def test_limpieza_de_registros_huerfanos_de_autopruebas(monkeypatch, tmp_path):
    data = tmp_path / "data"
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(data))
    real = tmp_path / "proyecto"
    real.mkdir()
    viva_selftest = tmp_path / "andromeda-selftest-git-x"
    viva_selftest.mkdir()
    _registra(data, {
        "a1": {"path": "/private/var/folders/zz/T/andromeda-selftest-git-11s4p_d2-wt-zzselftest", "name": "andromeda-selftest-git-11s4p_d2-wt-zzselftest", "parent": "a0"},
        "a2": {"path": str(real), "name": "proyecto"},
        "a3": {"path": str(tmp_path / "borrada-del-usuario"), "name": "borrada-del-usuario"},
        "a4": {"path": str(viva_selftest), "name": viva_selftest.name},
    })
    with TestClient(create_app()) as c:
        r = c.post("/api/code/folders/prune")
        assert r.status_code == 200, r.text
        assert sorted(r.json()["removed"]) == ["a1", "a4"]                # solo autopruebas; la del usuario se marca, no se borra
        ids = {f["id"]: f for f in c.get("/api/code/folders").json()["folders"]}
        assert set(ids) == {"a2", "a3"} and ids["a3"]["missing"] and not ids["a2"]["missing"]
        # sin prune explícito, listar también purga los de autopruebas inexistentes (migración)
    _registra(data, {"a1": {"path": "/private/var/folders/zz/T/andromeda-selftest-git-q-wt-zzselftest", "name": "andromeda-selftest-git-q-wt-zzselftest"}})
    with TestClient(create_app()) as c:
        assert c.get("/api/code/folders").json()["folders"] == []
