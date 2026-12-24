"""NEW-67 — diagnóstico y reparación guiada: detecta un fallo conocido y propone una corrección con vista previa que se puede deshacer;
tras una actualización fallida (migración → solo lectura) permite volver a la copia previa sin perder datos; el informe compartible no
contiene secretos ni rutas personales. Todo sobre una carpeta de datos temporal."""
import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

from app.core import doctor

ROOT = Path(__file__).resolve().parents[1]


def _db(path: Path, val: str, version: int):
    con = sqlite3.connect(path)                                  # open_db-ok: fixture
    con.execute("CREATE TABLE IF NOT EXISTS t(v TEXT)")
    con.execute("DELETE FROM t")
    con.execute("INSERT INTO t VALUES (?)", (val,))
    con.execute(f"PRAGMA user_version={version}")
    con.commit()
    con.close()


def _val(path: Path) -> str:
    con = sqlite3.connect(path)                                  # open_db-ok: fixture
    try:
        return con.execute("SELECT v FROM t").fetchone()[0]
    finally:
        con.close()


def test_instalacion_sana_sin_correcciones(tmp_path):
    (tmp_path / "settings.json").write_text("{}")
    _db(tmp_path / "chats.db", "x", 3)
    rep = doctor.run(tmp_path, version="1.2.0")
    assert rep["fixes"] == [] and rep["summary"]["fail"] == 0
    ids = {c["id"] for c in rep["checks"]}
    assert {"config", "runtime", "folders", "db:chats.db", "plugins", "secrets", "backups", "update"} <= ids


def test_json_danado_se_detecta_corrige_con_vista_previa_y_se_deshace(tmp_path):
    (tmp_path / "hooks.json").write_text("{roto")
    (tmp_path / "hooks.json.bak").write_text('{"hooks": []}')
    antes = set(p.name for p in tmp_path.iterdir())
    rep = doctor.run(tmp_path)
    fx = next(f for f in rep["fixes"] if f["id"] == "config:hooks.json")
    assert [o["op"] for o in fx["ops"]] == ["move", "copy"] and fx["reversible"]
    assert set(p.name for p in tmp_path.iterdir()) == antes                     # diagnosticar no cambia nada
    with pytest.raises(doctor.DoctorError) as e:
        doctor.apply(tmp_path, fx["id"], "huella-falsa")
    assert e.value.key == "err.doctor_confirm"
    r = doctor.apply(tmp_path, fx["id"], fx["confirm"])
    assert json.loads((tmp_path / "hooks.json").read_text()) == {"hooks": []}
    apartado = [p for p in tmp_path.iterdir() if p.name.startswith("hooks.json.doctor-")]
    assert len(apartado) == 1 and apartado[0].read_text() == "{roto"            # nada se borra
    assert doctor.run(tmp_path)["fixes"] == []
    doctor.undo(tmp_path, r["undo_id"])
    assert (tmp_path / "hooks.json").read_text() == "{roto"                      # deshecho exactamente
    with pytest.raises(doctor.DoctorError):
        doctor.undo(tmp_path, r["undo_id"])                                      # no se deshace dos veces


def test_runtime_huerfano(tmp_path):
    (tmp_path / "runtime.json").write_text(json.dumps({"pid": 999999, "port": 8771}))
    fx = next(f for f in doctor.run(tmp_path)["fixes"] if f["id"] == "runtime")
    doctor.apply(tmp_path, "runtime", fx["confirm"])
    assert not (tmp_path / "runtime.json").exists()


def test_base_danada_se_detecta(tmp_path):
    (tmp_path / "memory.db").write_bytes(b"esto no es sqlite" * 100)
    c = next(c for c in doctor.run(tmp_path)["checks"] if c["id"] == "db:memory.db")
    assert c["status"] == "fail"


def test_actualizacion_fallida_vuelve_atras_sin_perder_datos(tmp_path):
    _db(tmp_path / "chats.db", "a medio migrar", 4)
    (tmp_path / "chats.db-wal").write_bytes(b"wal")
    bk = tmp_path / "backups" / "20261120-101010-v3"
    bk.mkdir(parents=True)
    _db(bk / "chats.db", "datos buenos v3", 3)
    (tmp_path / doctor.LAST_GOOD).write_text(json.dumps({"version": "1.2.0"}))
    rep = doctor.run(tmp_path, version="1.3.0", read_only="migración v4 falló")
    up = next(c for c in rep["checks"] if c["id"] == "update")
    assert up["status"] == "fail" and up["last_good"] == "1.2.0" and "1.2.0" in up["hint"]
    fx = up["fix"]
    assert fx["restart_required"] and fx["id"] == "update:restore"
    r = doctor.apply(tmp_path, fx["id"], fx["confirm"], version="1.3.0", read_only="migración v4 falló")
    assert _val(tmp_path / "chats.db") == "datos buenos v3"
    assert not (tmp_path / "chats.db-wal").exists()
    apartadas = sorted(p.name for p in tmp_path.iterdir() if ".doctor-" in p.name)
    assert {n.split(".doctor-")[0] for n in apartadas} >= {"chats.db", "chats.db-wal"}   # la base actual y su WAL, apartadas
    assert _val(tmp_path / next(n for n in apartadas if n.startswith("chats.db.doctor-"))) == "a medio migrar"
    assert _val(bk / "chats.db") == "datos buenos v3"                            # la copia sigue intacta
    doctor.undo(tmp_path, r["undo_id"])
    assert (tmp_path / "chats.db-wal").read_bytes() == b"wal"                   # antes de abrirla (sqlite limpia un WAL falso)
    assert _val(tmp_path / "chats.db") == "a medio migrar"


def test_informe_compartible_sin_secretos_ni_rutas_personales(tmp_path, monkeypatch):
    home = str(Path.home())
    sub = Path(home) / "datos-andromeda-new67"
    sub.mkdir(parents=True, exist_ok=True)
    (sub / "clave sk-abcdefghijklmnopqrstuvwx.json").write_text("{roto")
    try:
        txt = doctor.shareable(doctor.run(sub))
    finally:
        for p in sub.iterdir():
            p.unlink()
        sub.rmdir()
    assert "sk-abcdefghijklmnopqrstuvwx" not in txt and home not in txt
    assert "ops" not in txt                                                       # solo id, estado, mensaje y pista


def test_ruta_fuera_de_la_carpeta_se_rechaza(tmp_path):
    with pytest.raises(doctor.DoctorError):
        doctor._inside(tmp_path, "../fuera.json")


def test_rutas_http(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        (tmp_path / "rotos.json").write_text("{")
        v = c.get("/api/diagnostics/doctor").json()
        fx = next(f for f in v["fixes"] if f["id"] == "config:rotos.json")
        assert c.post("/api/diagnostics/doctor/apply", json={"fix": fx["id"], "confirm": "x"}).status_code == 409
        assert c.post("/api/diagnostics/doctor/apply", json={"fix": "nope", "confirm": "x"}).status_code == 404
        r = c.post("/api/diagnostics/doctor/apply", json={"fix": fx["id"], "confirm": fx["confirm"]})
        assert r.status_code == 200
        assert c.post("/api/diagnostics/doctor/undo", json={"undo_id": r.json()["undo_id"]}).status_code == 200
        assert c.post("/api/diagnostics/doctor/undo", json={"undo_id": "nope"}).status_code == 404
        rep = c.get("/api/diagnostics/doctor/report")
        assert rep.status_code == 200 and str(tmp_path) not in rep.text


def test_cli_repair_pide_confirmacion():
    spec = importlib.util.spec_from_file_location("andromeda_cli_new67", ROOT / "cli" / "andromeda_cli.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    rep = {"checks": [{"id": "config:a.json", "status": "fail", "msg": "a.json dañado"}], "summary": {"fail": 1},
           "fixes": [{"id": "config:a.json", "text": "apartar", "confirm": "c1", "ops": [{"op": "move", "src": "a.json", "dst": "a.json.doctor"}]}]}
    posts = []
    import io
    rc = cli.run_repair("http://x", get=lambda u, t: rep, post=lambda u, b, t: posts.append(b) or {"undo_id": "u1"},
                        ask=lambda q: "n", out=io.StringIO())
    assert rc == cli.EXIT_ERROR and posts == []                                  # sin «s», no se aplica nada
    cli.run_repair("http://x", get=lambda u, t: rep, post=lambda u, b, t: posts.append(b) or {"undo_id": "u1"},
                   ask=lambda q: "s", out=io.StringIO())
    assert posts == [{"fix": "config:a.json", "confirm": "c1"}]
