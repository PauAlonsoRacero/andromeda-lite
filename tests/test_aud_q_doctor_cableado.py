"""AUD-Q: core/doctor.run incluye install_manifest.doctor y code/index_store.doctor_checks (solo lectura, sin activar nada)."""
from __future__ import annotations

from app.code import index_store as ix
from app.core import doctor


def _ids(dd):
    return {c["id"]: c for c in doctor.run(dd)["checks"]}


def test_sin_install_tx_ni_indice_no_aparecen(tmp_path, monkeypatch):
    monkeypatch.delenv(ix.ENV_FLAG, raising=False)
    ids = _ids(tmp_path)
    assert "install_tx" not in ids and not any(i.startswith("code_index") for i in ids)
    assert not (tmp_path / "install_tx").exists() and not (tmp_path / "code_index").exists()      # solo lectura


def test_install_tx_presente_se_comprueba(tmp_path, monkeypatch):
    monkeypatch.delenv(ix.ENV_FLAG, raising=False)
    (tmp_path / "install_tx").mkdir()
    c = _ids(tmp_path)["install_tx"]
    assert c["status"] == "ok"


def test_indice_de_codigo_solo_con_flag_y_existente(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (tmp_path / "code_index").mkdir()
    idx = ix.CodeIndex(proj, db_path=tmp_path / "code_index" / "x.db")
    idx.update()
    idx.close()
    monkeypatch.delenv(ix.ENV_FLAG, raising=False)
    assert not any(i.startswith("code_index") for i in _ids(tmp_path))                  # apagado de serie
    monkeypatch.setenv(ix.ENV_FLAG, "1")
    ids = _ids(tmp_path)
    assert ids["code_index.unparsed"]["status"] == "ok" and "code_index.skipped" in ids


def test_rutas_cuerpo_json_invalido_da_400_no_500():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.routes import cc_context

    app = FastAPI()
    app.include_router(cc_context.router)
    c = TestClient(app, raise_server_exceptions=False)
    for path in ("/api/cc/context/summarize-range", "/api/cc/model-switch/estimate"):
        r = c.post(path, content=b"{roto", headers={"content-type": "application/json"})
        assert r.status_code == 400, (path, r.status_code)
        r = c.post(path, content=b"[1,2]", headers={"content-type": "application/json"})
        assert r.status_code == 400, (path, r.status_code)


def test_cache_registro_installed_cost_se_invalida_por_mtime(tmp_path):
    from app.core import installed_cost as ic
    d = tmp_path / "skills"
    (d / "a").mkdir(parents=True)
    f = d / "a" / "SKILL.md"
    f.write_text("---\nname: a\ndescription: uno\n---\ncuerpo", encoding="utf-8")
    dirs = [(d, "p", ("code",))]
    r1 = ic._cached_registry(dirs)
    assert ic._cached_registry(dirs) is r1                      # sin cambios: se reutiliza
    f.write_text("---\nname: a\ndescription: dos dos dos\n---\ncuerpo más largo", encoding="utf-8")
    assert ic._cached_registry(dirs) is not r1                  # cambia tamaño/mtime: se reconstruye
