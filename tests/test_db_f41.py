"""F41 — todas las bases SQLite se abren con WAL, busy_timeout y foreign_keys."""
import re
import sqlite3
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "backend" / "app"


def test_f41_open_db_configura_wal_busy_timeout_y_foreign_keys(tmp_path):
    from app.core.db import open_db
    c = open_db(tmp_path / "x.db")
    try:
        assert c.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert c.execute("PRAGMA busy_timeout").fetchone()[0] >= 5000
        assert c.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    finally:
        c.close()


def test_f41_open_db_crea_la_carpeta(tmp_path):
    from app.core.db import open_db
    open_db(tmp_path / "a" / "b" / "x.db").close()
    assert (tmp_path / "a" / "b" / "x.db").exists()


def test_f41_un_escritor_espera_en_vez_de_fallar_con_database_is_locked(tmp_path):
    from app.core.db import open_db
    ruta = tmp_path / "x.db"
    a = open_db(ruta)
    a.execute("CREATE TABLE t(v INTEGER)")
    a.commit()
    a.execute("BEGIN IMMEDIATE")
    a.execute("INSERT INTO t VALUES (1)")
    resultado = {}

    def segundo():
        b = open_db(ruta, timeout=5)
        try:
            b.execute("INSERT INTO t VALUES (2)")
            b.commit()
            resultado["ok"] = True
        except sqlite3.OperationalError as e:
            resultado["error"] = str(e)
        finally:
            b.close()

    t = threading.Thread(target=segundo)
    t.start()
    time.sleep(0.5)
    a.commit()                       # libera el bloqueo: el segundo debe poder escribir
    t.join(timeout=10)
    assert resultado.get("ok") is True, resultado
    assert sorted(r[0] for r in a.execute("SELECT v FROM t")) == [1, 2]
    a.close()


def test_f41_ningun_modulo_abre_sqlite_sin_pasar_por_open_db():
    ofensores = []
    for f in APP.rglob("*.py"):
        if f.name == "db.py" and f.parent.name == "core":
            continue
        for n, linea in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"\bsqlite3\.connect\(", linea) and "# open_db-ok" not in linea:
                ofensores.append(f"{f.relative_to(ROOT)}:{n}")
    assert not ofensores, ofensores
