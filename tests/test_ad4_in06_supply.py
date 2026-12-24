"""Adenda 4 · IN-06 — cadena de suministro de modelos descargados (manifiesto, formato, hash, código remoto, sin red, licencia).
Sin red, sin perfil real: ficheros temporales con cabeceras mínimas."""
from __future__ import annotations

import hashlib
import json
import struct

import pytest

from app.core import model_manifest as mm


def _gguf(p, extra=b"x" * 64):
    p.write_bytes(b"GGUF" + struct.pack("<I", 3) + extra)
    return p


def _safetensors(p):
    hdr = b'{"__metadata__":{}}'
    p.write_bytes(struct.pack("<Q", len(hdr)) + hdr + b"\0" * 16)
    return p


def test_registro_gguf_lista_todo_y_licencia(tmp_path):
    m = mm.Manifest(tmp_path)
    f = _gguf(tmp_path / "a.gguf")
    e = m.register_local(f, name="a:q4", origin="huggingface", repo="org/a", quant="Q4_K_M", license="apache-2.0")
    assert e["sha256"] == hashlib.sha256(f.read_bytes()).hexdigest() and e["size"] == f.stat().st_size and e["date"]
    assert e["format"] == "gguf" and e["license_notice"]["level"] == "ok"
    lst = m.list()
    assert [x["name"] for x in lst] == ["a:q4"] and lst[0]["license"] == "apache-2.0" and lst[0]["repo"] == "org/a" and lst[0]["quant"] == "Q4_K_M"
    assert m.verify("a:q4")["ok"] is True


def test_hash_alterado_no_carga(tmp_path):
    m = mm.Manifest(tmp_path)
    f = _gguf(tmp_path / "a.gguf")
    m.register_local(f, name="a", license="mit")
    raw = bytearray(f.read_bytes())
    raw[-1] ^= 0xFF                                           # mismo tamaño, contenido distinto
    f.write_bytes(bytes(raw))
    v = m.verify("a")
    assert v["ok"] is False and v["status"] == "hash_mismatch"
    f.write_bytes(bytes(raw) + b"extra")
    assert m.verify("a")["status"] == "size_mismatch"
    f.unlink()
    assert m.verify("a")["status"] == "missing"
    assert m.verify("desconocido")["status"] == "unknown_model"


def test_pickle_rechazado_por_contenido_y_extension(tmp_path):
    m = mm.Manifest(tmp_path)
    p = tmp_path / "disfrazado.gguf"
    p.write_bytes(b"\x80\x04" + b"cos\nsystem\n" * 4)           # pickle con extensión engañosa
    with pytest.raises(ValueError, match="pickle"):
        m.register_local(p, name="d")
    for ext in (".pt", ".bin", ".pkl", ".ckpt"):
        q = tmp_path / f"w{ext}"
        _gguf(q)                                             # aunque el contenido sea GGUF, la extensión insegura se rechaza con motivo
        r = mm.preview_add(q)
        assert r["allowed"] is False and any("deserialización insegura" in x for x in r["reasons"])
    z = tmp_path / "torch.safetensors"
    z.write_bytes(b"PK\x03\x04" + b"0" * 40)                 # zip de torch.save
    assert mm.preview_add(z)["allowed"] is False
    assert m.list() == []


def test_safetensors_admitido_y_cabecera_falsa_no(tmp_path):
    assert mm.preview_add(_safetensors(tmp_path / "m.safetensors"))["allowed"] is True
    bad = tmp_path / "x.gguf"
    bad.write_bytes(b"not a model at all")
    r = mm.preview_add(bad)
    assert r["allowed"] is False and r["reasons"]


def test_trust_remote_code_rechazado_con_motivo(tmp_path):
    m = mm.Manifest(tmp_path)
    f = _safetensors(tmp_path / "m.safetensors")
    pv = mm.preview_add(f, config={"auto_map": {"AutoModel": "modeling_x.X"}}, files=["modeling_x.py", "config.json"])
    assert pv["allowed"] is False and any("remoto" in r for r in pv["reasons"]) and any("auto_map" in r for r in pv["reasons"])
    with pytest.raises(ValueError, match="código remoto"):
        m.register_local(f, name="rc", config={"trust_remote_code": True})
    assert m.list() == []
    assert mm.check_remote_code({}, ["config.json", "model.safetensors"])["requires_remote_code"] is False


def test_sha_esperado_publicado_debe_coincidir(tmp_path):
    m = mm.Manifest(tmp_path)
    f = _gguf(tmp_path / "a.gguf")
    with pytest.raises(ValueError, match="no coincide"):
        m.register_local(f, name="a", expected_sha256="0" * 64)
    with pytest.raises(ValueError, match="no válido"):
        m.register_local(f, name="a", expected_sha256="zz")
    ok = m.register_local(f, name="a", expected_sha256=hashlib.sha256(f.read_bytes()).hexdigest().upper())
    assert ok["sha256"]


def test_modo_sin_red_solo_cache(tmp_path):
    assert mm.plan_fetch("huggingface", offline=True, cached=False)["allowed"] is False
    assert mm.plan_fetch("huggingface", offline=True, cached=True) == {"allowed": True, "source": "cache", "reason": ""}
    assert mm.plan_fetch("huggingface", offline=False)["source"] == "network"
    m = mm.Manifest(tmp_path)
    f = _gguf(tmp_path / "a.gguf")
    m.register_local(f, name="a", license="mit")
    f.unlink()
    v = m.verify("a", offline=True)
    assert v["status"] == "missing" and "sin red" in v["reason"]


def test_licencia_avisos_y_nombre_hostil(tmp_path):
    assert mm.license_notice("")["level"] == "unknown"
    assert mm.license_notice("llama3.1")["level"] == "review"
    assert mm.license_notice("cc-by-nc-4.0")["level"] == "review"
    assert mm.license_notice("mit")["level"] == "ok"
    m = mm.Manifest(tmp_path)
    f = _gguf(tmp_path / "a.gguf")
    with pytest.raises(ValueError, match="nombre"):
        m.register_local(f, name="../../etc/passwd x")
    e = m.register_local(f, name="a", license="MIT\x00\n" + "x" * 500, repo="r\x1b[31m")
    assert len(e["license"]) <= 80 and "\x1b" not in e["repo"]


def test_manifiesto_corrupto_no_rompe_y_quitar_es_reversible(tmp_path):
    m = mm.Manifest(tmp_path)
    m.dir.mkdir(parents=True)
    m.file.write_text("{no json", encoding="utf-8")
    assert m.list() == []
    f = _gguf(tmp_path / "a.gguf")
    m.register_local(f, name="a", license="mit")
    assert m.remove("a") is True and m.remove("a") is False and f.exists()
    json.loads(m.file.read_text(encoding="utf-8"))


def test_rutas_http(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.core import paths
    from app.routes import ad4_models as r
    monkeypatch.setenv(paths.ENV_VAR, str(tmp_path / "d"))
    app = FastAPI()
    app.include_router(r.supply_router, prefix="/api/models-supply")
    c = TestClient(app)
    f = _gguf(tmp_path / "a.gguf")
    assert c.post("/api/models-supply/register", json={"path": str(f), "name": "a", "license": "apache-2.0"}).status_code == 200
    assert c.get("/api/models-supply").json()["models"][0]["name"] == "a"
    assert c.post("/api/models-supply/verify", json={"name": "a"}).json()["ok"] is True
    bad = tmp_path / "w.pt"
    bad.write_bytes(b"\x80\x04zz")
    resp = c.post("/api/models-supply/register", json={"path": str(bad), "name": "w"})
    assert resp.status_code == 422 and "insegura" in resp.json()["error"]
    assert c.post("/api/models-supply/preview", json={"path": str(bad)}).json()["allowed"] is False
