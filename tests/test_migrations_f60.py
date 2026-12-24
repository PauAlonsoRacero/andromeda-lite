"""F60 — migraciones con versión de esquema, copia previa, restauración y modo lectura."""
import sqlite3

import pytest

from app.migrations.runner import Migration, ResumableJob, run_migrations


def _m1(conn):
    conn.execute("CREATE TABLE notas(id INTEGER PRIMARY KEY, texto TEXT)")
    conn.execute("INSERT INTO notas(texto) VALUES ('uno')")


def _m2(conn):
    conn.execute("ALTER TABLE notas ADD COLUMN autor TEXT DEFAULT 'yo'")


def _m2_roto(conn):
    conn.execute("ALTER TABLE notas ADD COLUMN autor TEXT DEFAULT 'yo'")
    raise RuntimeError("fallo simulado a mitad de migración")


def _version(path):
    c = sqlite3.connect(path)
    try:
        return c.execute("PRAGMA user_version").fetchone()[0]
    finally:
        c.close()


def _filas(path, sql):
    c = sqlite3.connect(path)
    try:
        return c.execute(sql).fetchall()
    finally:
        c.close()


def test_f60_aplica_en_orden_y_marca_la_version(tmp_path):
    db = tmp_path / "d.db"
    r = run_migrations(db, [Migration(1, "tabla", _m1), Migration(2, "autor", _m2)], backup_root=tmp_path / "bk")
    assert r.ok and r.applied == [1, 2] and r.from_version == 0 and r.to_version == 2
    assert _version(db) == 2
    assert _filas(db, "SELECT texto, autor FROM notas") == [("uno", "yo")]


def test_f60_es_idempotente_y_sin_trabajo_no_hace_copia(tmp_path):
    db = tmp_path / "d.db"
    ms = [Migration(1, "tabla", _m1)]
    run_migrations(db, ms, backup_root=tmp_path / "bk")
    bk = tmp_path / "bk"
    antes = sorted(bk.iterdir()) if bk.exists() else []          # base nueva: sin copia que hacer
    r = run_migrations(db, ms, backup_root=bk)
    assert r.ok and r.applied == []
    assert (sorted(bk.iterdir()) if bk.exists() else []) == antes   # nada nuevo
    assert _filas(db, "SELECT COUNT(*) FROM notas") == [(1,)]    # no se repitió el INSERT


def test_f60_copia_previa_con_los_datos_de_antes(tmp_path):
    db = tmp_path / "d.db"
    run_migrations(db, [Migration(1, "tabla", _m1)], backup_root=tmp_path / "bk")
    r = run_migrations(db, [Migration(1, "tabla", _m1), Migration(2, "autor", _m2)], backup_root=tmp_path / "bk")
    assert r.backup_path and r.backup_path.exists()
    assert "v1" in r.backup_path.parent.name
    assert _filas(r.backup_path, "SELECT texto FROM notas") == [("uno",)]
    assert _version(r.backup_path) == 1                           # la copia es la versión anterior


def test_f60_un_fallo_restaura_la_copia_y_avisa(tmp_path):
    db = tmp_path / "d.db"
    run_migrations(db, [Migration(1, "tabla", _m1)], backup_root=tmp_path / "bk")
    r = run_migrations(db, [Migration(1, "tabla", _m1), Migration(2, "autor", _m2_roto)], backup_root=tmp_path / "bk")
    assert not r.ok and r.read_only is True
    assert "fallo simulado" in r.error and "2" in r.error
    assert _version(db) == 1
    assert _filas(db, "SELECT texto FROM notas") == [("uno",)]
    cols = [c[1] for c in _filas(db, "PRAGMA table_info(notas)")]
    assert "autor" not in cols                                    # el ALTER a medias se deshizo


def test_f60_un_fallo_en_la_primera_migracion_deja_la_base_como_estaba(tmp_path):
    db = tmp_path / "d.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE previa(x)")
    c.execute("INSERT INTO previa VALUES (42)")
    c.commit()
    c.close()

    def rota(conn):
        conn.execute("CREATE TABLE nueva(y)")
        raise RuntimeError("boom")

    r = run_migrations(db, [Migration(1, "rota", rota)], backup_root=tmp_path / "bk")
    assert not r.ok
    assert _filas(db, "SELECT x FROM previa") == [(42,)]
    assert _filas(db, "SELECT name FROM sqlite_master WHERE name='nueva'") == []
    assert _version(db) == 0


def test_f60_versiones_duplicadas_o_desordenadas_se_rechazan(tmp_path):
    with pytest.raises(ValueError):
        run_migrations(tmp_path / "d.db", [Migration(2, "a", _m1), Migration(1, "b", _m2)], backup_root=tmp_path / "bk")
    with pytest.raises(ValueError):
        run_migrations(tmp_path / "e.db", [Migration(1, "a", _m1), Migration(1, "b", _m2)], backup_root=tmp_path / "bk")


def test_f60_base_de_una_version_futura_no_se_toca(tmp_path):
    db = tmp_path / "d.db"
    c = sqlite3.connect(db)
    c.execute("PRAGMA user_version=9")
    c.execute("CREATE TABLE z(a)")
    c.commit()
    c.close()
    r = run_migrations(db, [Migration(1, "tabla", _m1)], backup_root=tmp_path / "bk")
    assert not r.ok and r.read_only is True and "más nueva" in r.error
    assert _version(db) == 9


# ── trabajos largos reanudables ─────────────────────────────────────────────
def test_f60_trabajo_reanudable_continua_donde_lo_dejo(tmp_path):
    db = tmp_path / "j.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE items(id INTEGER PRIMARY KEY, hecho INTEGER DEFAULT 0)")
    c.executemany("INSERT INTO items(id) VALUES (?)", [(i,) for i in range(1, 26)])
    c.commit()
    c.close()

    def paso(conn, lote):
        filas = conn.execute("SELECT id FROM items WHERE hecho=0 ORDER BY id LIMIT ?", (lote,)).fetchall()
        for (i,) in filas:
            conn.execute("UPDATE items SET hecho=1 WHERE id=?", (i,))
        return len(filas) < lote                       # True = terminó

    job = ResumableJob(db, "marcar", paso, batch=10)
    assert job.run(max_batches=1) is False             # se «interrumpe» tras 1 lote
    assert _filas(db, "SELECT COUNT(*) FROM items WHERE hecho=1") == [(10,)]
    job2 = ResumableJob(db, "marcar", paso, batch=10)  # «reinicio de la app»
    assert job2.run() is True
    assert _filas(db, "SELECT COUNT(*) FROM items WHERE hecho=1") == [(25,)]
    assert ResumableJob(db, "marcar", paso, batch=10).is_done() is True


# ── modo solo lectura de la app ─────────────────────────────────────────────
def test_f60_la_app_en_modo_lectura_rechaza_escrituras_y_lo_dice(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    from fastapi.testclient import TestClient
    from app import create_app
    app = create_app()
    with TestClient(app) as c:
        app.state.read_only_reason = "migración 2 (x) de chats.db falló: boom"
        r = c.post("/api/files/write", json={"path": "a.txt", "content": "x"})
        assert r.status_code == 503
        cuerpo = r.json()
        assert cuerpo["read_only"] is True and "boom" in cuerpo["error"]
        assert not (tmp_path / "a.txt").exists()
        assert c.get("/api/files/list").status_code == 200           # leer sigue funcionando
        h = c.get("/api/health")
        assert h.json()["read_only"] == app.state.read_only_reason


def test_f60_arranque_normal_no_esta_en_modo_lectura(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    from fastapi.testclient import TestClient
    from app import create_app
    app = create_app()
    with TestClient(app) as c:
        assert getattr(app.state, "read_only_reason", None) is None
        assert c.post("/api/files/write", json={"path": "a.txt", "content": "x"}).status_code == 200
