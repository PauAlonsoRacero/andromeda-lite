"""N3-021/022/023 (maestro ver4.2): alta inicial atómica, cambio de contraseña con el mismo bloqueo progresivo que
login/reauth, y SQLite de auth sin DDL por petición ni conexiones sin cerrar."""
import asyncio
import sqlite3
import threading

import httpx
import pytest
from fastapi import FastAPI


@pytest.fixture
def auth(tmp_path, monkeypatch):
    from app.routes import auth as a
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(a, "_FALLOS", {})
    monkeypatch.setattr(a, "_ITER", 1000)             # KDF barato: no es lo que se prueba aquí
    getattr(a, "_SCHEMA_LISTO", set()).clear()
    return a


def _cliente(a):
    app = FastAPI()
    app.include_router(a.router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


# ── N3-021 ───────────────────────────────────────────────────────────────────────────────────────────────────────
async def test_n3_021_dos_altas_iniciales_simultaneas_solo_una(auth, monkeypatch):
    barrera = threading.Barrier(2, timeout=10)
    real = auth._hash

    def hash_con_barrera(pw, salt, iterations=auth._ITER):
        barrera.wait()                                 # ambas peticiones ya pasaron el chequeo «no hay usuarios»
        return real(pw, salt, iterations)
    monkeypatch.setattr(auth, "_hash", hash_con_barrera)
    async with _cliente(auth) as c:
        r = await asyncio.gather(
            c.post("/api/auth/register", json={"username": "uno", "password": "clave-larga-1"}),
            c.post("/api/auth/register", json={"username": "dos", "password": "clave-larga-2"}))
    assert sorted(x.status_code for x in r) == [200, 403], [x.text for x in r]
    db = sqlite3.connect(auth._db_path())
    try:
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
    finally:
        db.close()


# ── N3-022 ───────────────────────────────────────────────────────────────────────────────────────────────────────
async def test_n3_022_change_password_usa_bloqueo_progresivo(auth, monkeypatch):
    async def _nada(*a, **k):
        return None
    monkeypatch.setattr(auth.asyncio, "sleep", _nada)
    async with _cliente(auth) as c:
        tok = (await c.post("/api/auth/register", json={"username": "pau", "password": "clave-larga-1"})).json()["token"]
        h = {"Authorization": f"Bearer {tok}"}
        codigos = []
        for _ in range(auth._LOCK_AFTER + 2):
            r = await c.post("/api/auth/change-password", headers=h,
                             json={"current_password": "mala", "new_password": "nueva-clave-9"})
            codigos.append(r.status_code)
        assert codigos[:auth._LOCK_AFTER] == [403] * auth._LOCK_AFTER
        assert codigos[-1] == 429
        # bloqueado: ni siquiera la clave correcta entra y no se paga otro KDF
        r = await c.post("/api/auth/change-password", headers=h,
                         json={"current_password": "clave-larga-1", "new_password": "nueva-clave-9"})
        assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0


async def test_n3_022_intentos_concurrentes_no_evaden_el_limite(auth, monkeypatch):
    llamadas = []

    def verify_falso(password, salt, record):
        llamadas.append(1)
        return False
    async with _cliente(auth) as c:
        tok = (await c.post("/api/auth/register", json={"username": "pau", "password": "clave-larga-1"})).json()["token"]
        monkeypatch.setattr(auth, "_verify", verify_falso)
        h = {"Authorization": f"Bearer {tok}"}
        r = await asyncio.gather(*[c.post("/api/auth/change-password", headers=h,
                                          json={"current_password": "x", "new_password": "nueva-clave-9"})
                                   for _ in range(12)])
    assert len(llamadas) <= auth._LOCK_AFTER, len(llamadas)
    assert any(x.status_code == 429 for x in r)


async def test_n3_022_exito_reinicia_solo_al_propio_usuario(auth):
    auth._anota_fallo("otro")
    async with _cliente(auth) as c:
        tok = (await c.post("/api/auth/register", json={"username": "pau", "password": "clave-larga-1"})).json()["token"]
        auth._anota_fallo("pau")
        r = await c.post("/api/auth/change-password", headers={"Authorization": f"Bearer {tok}"},
                         json={"current_password": "clave-larga-1", "new_password": "nueva-clave-9"})
        assert r.status_code == 200
    assert "pau" not in auth._FALLOS and "otro" in auth._FALLOS


# ── N3-023 ───────────────────────────────────────────────────────────────────────────────────────────────────────
def test_n3_023_lecturas_sin_ddl_y_conexiones_cerradas(auth, monkeypatch):
    with auth._conn() as c:                           # primera vez: migra
        assert c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
    sentencias = []
    abiertas = []
    real_conn = sqlite3.Connection

    class Espia(real_conn):
        def execute(self, sql, *a, **k):
            sentencias.append(sql.strip().split()[0].upper() + " " + sql.strip().split()[1].upper() if len(sql.split()) > 1 else sql)
            return super().execute(sql, *a, **k)

        def executescript(self, sql):
            sentencias.append("SCRIPT")
            return super().executescript(sql)

    from app.core import db as dbmod
    real_open = dbmod.open_db

    def open_espia(path, **kw):
        kw["factory"] = type("EspiaC", (kw.get("factory") or real_conn, Espia), {}) if kw.get("factory") else Espia
        c = real_open(path, **kw)
        abiertas.append(c)
        return c
    monkeypatch.setattr(auth, "open_db", open_espia)
    for _ in range(3):
        with auth._conn() as c:
            c.execute("SELECT 1").fetchone()
    assert "SCRIPT" not in sentencias and not any(s.startswith(("CREATE", "ALTER")) for s in sentencias), sentencias
    assert not any(s.startswith("PRAGMA TABLE_INFO") for s in sentencias)
    for c in abiertas:                                 # el contexto cierra la conexión
        with pytest.raises(sqlite3.ProgrammingError):
            c.execute("SELECT 1")


async def test_n3_023_endpoints_no_bloquean_el_bucle(auth, monkeypatch):
    """El trabajo SQLite corre en un hilo distinto al del bucle de eventos."""
    hilos = set()
    real = auth._conn

    def conn_espia():
        hilos.add(threading.get_ident())
        return real()
    monkeypatch.setattr(auth, "_conn", conn_espia)
    async with _cliente(auth) as c:
        await c.get("/api/auth/status")
        await c.post("/api/auth/register", json={"username": "pau", "password": "clave-larga-1"})
        await c.post("/api/auth/login", json={"username": "pau", "password": "clave-larga-1"})
    assert threading.get_ident() not in hilos
