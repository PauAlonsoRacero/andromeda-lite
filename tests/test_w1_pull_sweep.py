"""W1-4 — cableado: llamacpp sweep periódico (solo con el gestor habilitado) y registro en el manifiesto al terminar una descarga."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import model_manifest as mm
from app.core import paths
from app.routes import ad4_models

ROOT = Path(__file__).parent.parent


@pytest.fixture(autouse=True)
def datos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv(paths.ENV_VAR, str(tmp_path))


def _ollama(tmp_path, name="qwen:7b", host="registry.ollama.ai", ns="library", *, blob=True):
    base = tmp_path / "ollama_models"
    data = b"GGUF" + b"\2" * 200
    dg = hashlib.sha256(data).hexdigest()
    mf = base / "manifests" / host / ns / name.split(":")[0] / (name.split(":")[1] if ":" in name else "latest")
    mf.parent.mkdir(parents=True)
    mf.write_text(json.dumps({"layers": [{"mediaType": "application/vnd.ollama.image.template", "digest": "sha256:" + "a" * 64},
                                         {"mediaType": "application/vnd.ollama.image.model", "digest": "sha256:" + dg}]}))
    (base / "blobs").mkdir(parents=True)
    if blob:
        (base / "blobs" / f"sha256-{dg}").write_bytes(data)
    return base, dg


def test_blob_path_y_registro(tmp_path):
    base, dg = _ollama(tmp_path)
    assert mm.ollama_blob_path("qwen:7b", base).name == f"sha256-{dg}"
    man = mm.Manifest(tmp_path)
    e = mm.register_ollama_pull(man, "qwen:7b", base)
    assert e["name"] == "qwen:7b" and e["origin"] == "ollama" and e["sha256"] == dg and e["format"] == "gguf"
    assert man.verify("qwen:7b")["ok"] is True


def test_nombres_con_host_y_namespace(tmp_path):
    base, dg = _ollama(tmp_path, "m:q4", host="hf.co", ns="user")
    assert mm.ollama_blob_path("hf.co/user/m:q4", base) is not None
    assert mm.ollama_blob_path("user/m:q4", base) is None             # otro host: no existe


@pytest.mark.parametrize("nombre", ["", "../../etc/passwd:x", "nada:1", "a b:c", "x.y/../../z:1", "m:../../t"])
def test_no_localizable_devuelve_none_sin_lanzar(tmp_path, nombre):
    base, _ = _ollama(tmp_path)
    assert mm.ollama_blob_path(nombre, base) is None
    assert mm.register_ollama_pull(mm.Manifest(tmp_path), nombre, base) is None


def test_blob_ausente_o_corrupto_no_registra(tmp_path):
    base, dg = _ollama(tmp_path, blob=False)
    assert mm.register_ollama_pull(mm.Manifest(tmp_path), "qwen:7b", base) is None
    (base / "blobs" / f"sha256-{dg}").write_bytes(b"GGUF" + b"\3" * 10)       # contenido ≠ digest del manifiesto
    man = mm.Manifest(tmp_path)
    assert mm.register_ollama_pull(man, "qwen:7b", base) is None and man.list() == []


def test_register_pull_usa_el_manifiesto_de_la_app(tmp_path, monkeypatch):
    base, dg = _ollama(tmp_path)
    monkeypatch.setenv("OLLAMA_MODELS", str(base))
    app = SimpleNamespace(state=SimpleNamespace())
    e = asyncio.run(ad4_models.register_pull(app, "qwen:7b"))
    assert e["sha256"] == dg and [m["name"] for m in app.state.ad4_manifest.list()] == ["qwen:7b"]
    assert asyncio.run(ad4_models.register_pull(app, "otro:1")) is None


class FakeMgr:
    def __init__(self, enabled, running):
        self.enabled, self.running, self.swept = enabled, running, 0

    def config(self):
        return {"enabled": self.enabled}

    def status(self):
        return {"running": self.running}

    def sweep(self):
        self.swept += 1
        return "idle"


def _app(mgr=None):
    return SimpleNamespace(state=SimpleNamespace(**({"ad4_llamacpp": mgr} if mgr is not None else {})))


def test_sweep_tick_solo_con_gestor_habilitado_o_en_marcha():
    assert ad4_models.sweep_tick(_app()) is None                                   # sin gestor: no hace nada (ni lo crea)
    a = _app(FakeMgr(False, False))
    assert ad4_models.sweep_tick(a) is None and a.state.ad4_llamacpp.swept == 0
    assert ad4_models.sweep_tick(_app(FakeMgr(True, False))) == "idle"
    m = FakeMgr(False, True)
    assert ad4_models.sweep_tick(_app(m)) == "idle" and m.swept == 1               # deshabilitado con proceso vivo: se barre igual


def test_sweep_real_cierra_por_inactividad(tmp_path):
    from app.core.llamacpp_manager import LlamaCppManager
    t = [1000.0]
    mgr = LlamaCppManager(tmp_path, mm.Manifest(tmp_path), clock=lambda: t[0])
    mgr._run = {"proc": object(), "model": "m", "port": 1, "key": "k", "started": 1000.0, "last_used": 1000.0, "argv": []}
    mgr._alive = lambda: True
    mgr.stop = lambda: True
    mgr.set_config({"enabled": True})
    t[0] += mgr.config()["idle_seconds"] + 1
    assert ad4_models.sweep_tick(_app(mgr)) == "idle"


def test_cableado_en_lifespan_y_pull():
    init = (ROOT / "backend/app/__init__.py").read_text(encoding="utf-8")
    assert re.search(r'"llamacpp_sweep", 30, lambda: _llama_sweep\(app\)', init) and "_llamacpp_sweep_task" in init
    assert init.count("_llamacpp_sweep_task") == 2                                  # creada y cancelada al cerrar
    models = (ROOT / "backend/app/routes/models.py").read_text(encoding="utf-8")
    assert "register_pull" in models and "on_success=_tras_descarga" in models
