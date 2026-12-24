"""
auth.py — Autenticación local de Andromeda (estilo "inicia sesión para entrar").

Diseño:
  - Usuarios en SQLite (ANDROMEDA_DATA_DIR/users.db), contraseña con
    PBKDF2-HMAC-SHA256 (600k iteraciones, formato versionado; los hashes antiguos
    de 210k se migran solos al iniciar sesión) + salt aleatoria por usuario.
  - Sesiones con token aleatorio de 256 bits guardado HASHEADO en BD
    (robar la BD no da tokens válidos). Expiran a los 30 días. Revocables.
  - El gate se activa con ANDROMEDA_AUTH_REQUIRED=1 (el .exe/.app lo activan;
    en Docker es opcional). Sin usuarios creados, el primer registro es libre.
  - Campo `plan` (free/pro) preparado para suscripciones futuras.
"""
from __future__ import annotations

from app.platform_support import paths as _paths
from app.core.db import open_db
from app.security.password_policy import PBKDF2_ITERATIONS as _ITER
import hashlib
import asyncio
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
import weakref
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/auth", tags=["auth"])

_LEGACY_ITER = 210_000       # hashes guardados antes (32 bytes en crudo, sin prefijo)
_PREFIX = b"pbkdf2-sha256$"
_SESSION_TTL = 30 * 24 * 3600


def _db_path() -> Path:
    d = _paths.data_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / "users.db"


class _ConnAuth(sqlite3.Connection):
    """N3-023: `with _conn() as c` confirma/revierte Y CIERRA (sqlite3 por sí solo no cierra al salir del `with`)."""

    def __exit__(self, *exc):
        try:
            return super().__exit__(*exc)
        finally:
            self.close()


_SCHEMA = """
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY,
        username TEXT UNIQUE NOT NULL,
        salt BLOB NOT NULL,
        pwhash BLOB NOT NULL,
        plan TEXT NOT NULL DEFAULT 'free',
        created_at REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        expires_at REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS profiles (
        user_id INTEGER PRIMARY KEY,
        display_name TEXT DEFAULT '',
        email TEXT DEFAULT '',
        location TEXT DEFAULT '',
        organization TEXT DEFAULT '',
        updated_at REAL DEFAULT 0
    );
"""
_SCHEMA_LISTO: set[str] = set()                      # bases (ruta) ya migradas en este proceso
_SCHEMA_LOCK = threading.Lock()


def _migrar(path: Path) -> None:
    """DDL + migración aditiva, UNA vez por base y proceso (antes se repetía en cada petición, también en las lecturas)."""
    c = open_db(path)
    try:
        c.executescript(_SCHEMA)
        # SEC-08: lista de sesiones (cuándo se abrió y desde qué cliente). Migración aditiva: no borra nada.
        cols = {r[1] for r in c.execute("PRAGMA table_info(sessions)")}
        if "created_at" not in cols:
            c.execute("ALTER TABLE sessions ADD COLUMN created_at REAL DEFAULT 0")
        if "client" not in cols:
            c.execute("ALTER TABLE sessions ADD COLUMN client TEXT DEFAULT ''")
        c.commit()
    finally:
        c.close()


def _conn() -> sqlite3.Connection:
    path = _db_path()
    clave = str(path)
    if clave not in _SCHEMA_LISTO or not path.exists():
        with _SCHEMA_LOCK:
            if clave not in _SCHEMA_LISTO or not path.exists():
                _migrar(path)
                _SCHEMA_LISTO.add(clave)
    c = open_db(path, check_same_thread=False, factory=_ConnAuth)
    c.row_factory = sqlite3.Row
    return c


async def _db(fn, *args):
    """N3-023: unidad de trabajo SQLite en un hilo (con su propia conexión, cerrada al terminar): no bloquea el bucle."""
    def _run():
        with _conn() as c:
            return fn(c, *args)
    return await asyncio.to_thread(_run)


def _client_of(request: Request) -> str:
    """Etiqueta corta del cliente (nunca la IP ni nada identificativo): «Andromeda (escritorio)», «CLI», «navegador»."""
    ua = (request.headers.get("user-agent") or "").lower()
    if "andromeda-cli" in ua:
        return "CLI"
    if "pywebview" in ua or ("applewebkit" in ua and "safari" not in ua):
        return "escritorio"
    return "navegador" if ua else "desconocido"


def _open_session(c: sqlite3.Connection, user_id: int, request: Request, client: str | None = None) -> str:
    token = secrets.token_urlsafe(32)
    c.execute("INSERT INTO sessions (token_hash, user_id, expires_at, created_at, client) VALUES (?,?,?,?,?)",
              (_hash_token(token), user_id, time.time() + _SESSION_TTL, time.time(), client if client is not None else _client_of(request)))
    return token


def _hash(password: str, salt: bytes, iterations: int = _ITER) -> bytes:
    """Registro versionado: b"pbkdf2-sha256$<iteraciones>$" + resumen. Lleva sus iteraciones para poder subirlas sin romper nada."""
    return _PREFIX + str(iterations).encode() + b"$" + hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)


def _parse(record: bytes) -> tuple[int, bytes]:
    record = bytes(record)
    if record.startswith(_PREFIX):
        it, _, digest = record[len(_PREFIX):].partition(b"$")
        return int(it), digest
    return _LEGACY_ITER, record                       # formato anterior: resumen en crudo con 210k


def _verify(password: str, salt: bytes, record: bytes) -> bool:
    it, digest = _parse(record)
    return hmac.compare_digest(hashlib.pbkdf2_hmac("sha256", password.encode(), bytes(salt), it), digest)


def _needs_rehash(record: bytes) -> bool:
    return _parse(record)[0] < _ITER


_DUMMY_SALT = secrets.token_bytes(16)
_DUMMY = None


def _verify_or_dummy(row, password: str) -> bool:
    """Si el usuario no existe se calcula igualmente un hash: el tiempo de respuesta no revela qué usuarios existen."""
    global _DUMMY
    if row is None:
        if _DUMMY is None:
            _DUMMY = _hash("x", _DUMMY_SALT)
        _verify(password, _DUMMY_SALT, _DUMMY)
        return False
    return _verify(password, row["salt"], row["pwhash"])


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def auth_required() -> bool:
    return os.environ.get("ANDROMEDA_AUTH_REQUIRED") == "1"


def account_token(request: Request) -> str:
    """Token de la cuenta: `Authorization: Bearer` primero. X-Andromeda-Token es el token LOCAL de la sesión (F21) y solo se
    acepta como alternativa por compatibilidad con clientes anteriores (scripts, pruebas)."""
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer ") and auth[7:].strip():
        return auth[7:].strip()
    return request.headers.get("X-Andromeda-Token") or ""


def current_user(request: Request) -> dict | None:
    """Devuelve {id, username, plan} si el token de la petición es válido."""
    token = account_token(request)
    if not token:
        return None
    with _conn() as c:
        row = c.execute(
            "SELECT u.id, u.username, u.plan, s.expires_at FROM sessions s "
            "JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?",
            (_hash_token(token),),
        ).fetchone()
    if not row or row["expires_at"] < time.time():
        return None
    return {"id": row["id"], "username": row["username"], "plan": row["plan"]}


@router.get("/status")
async def status(request: Request) -> JSONResponse:
    n_users = await _db(lambda c: c.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"])
    user = await asyncio.to_thread(current_user, request)
    return JSONResponse(content={
        "auth_required": auth_required(),
        "has_users": n_users > 0,
        "logged_in": user is not None,
        "user": user,
    })


# SEC-08 (G-026): bloqueo progresivo por USUARIO (no por IP: en escritorio todo llega de 127.0.0.1). Tras _LOCK_AFTER
# fallos seguidos, cada fallo nuevo bloquea ese nombre 30 s × 2^n (tope 15 min). Vale también para nombres que no existen:
# así el bloqueo no revela qué usuarios hay. Acertar la contraseña reinicia el contador. Vive en memoria: reiniciar la app
# lo borra (aceptable en escritorio; documentado en docs/STATE.md).
_LOCK_AFTER = 5
_LOCK_BASE_S = 30.0
_LOCK_MAX_S = 900.0
_FALLOS: dict[str, tuple[int, float]] = {}           # usuario → (fallos seguidos, bloqueado_hasta)
_USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._]{2,31}$")


def _bloqueado(username: str, now: float | None = None) -> float:
    """Segundos que faltan para poder volver a intentarlo (0 = libre)."""
    now = time.time() if now is None else now
    return max(0.0, _FALLOS.get(username, (0, 0.0))[1] - now)


def _anota_fallo(username: str, now: float | None = None) -> None:
    now = time.time() if now is None else now
    n = _FALLOS.get(username, (0, 0.0))[0] + 1
    hasta = now + min(_LOCK_MAX_S, _LOCK_BASE_S * 2 ** min(n - _LOCK_AFTER, 20)) if n >= _LOCK_AFTER else 0.0
    _FALLOS[username] = (n, hasta)
    if len(_FALLOS) > 10_000:                          # nombres inventados a millares: fuera los más viejos
        for k in sorted(_FALLOS, key=lambda k: _FALLOS[k][1])[:1000]:
            _FALLOS.pop(k, None)


MAX_PASSWORD_BYTES = 4096


async def _credentials(request: Request) -> tuple[str, str] | None:
    try:
        body = await request.json()
        if not isinstance(body, dict):
            return None
        name, password = body.get("username", ""), body.get("password", "")
        if not isinstance(name, str) or not isinstance(password, str) or len(name) > 1024:
            return None
        if len(password) > MAX_PASSWORD_BYTES or len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
            return None
    except (ValueError, UnicodeError):
        return None
    return name.strip().lower(), password


@router.post("/register")
async def register(request: Request) -> JSONResponse:
    credentials = await _credentials(request)
    if credentials is None:
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_input"})
    username, password = credentials
    # SEC-08: solo ASCII (antes `isalnum()` aceptaba letras de cualquier alfabeto y homógrafos como «раu»).
    if not _USERNAME_RE.match(username):
        return JSONResponse(status_code=400, content={"error_key": "err.username_format"})
    # SEC-08: alta abierta solo mientras no hay ninguna cuenta; después, únicamente con la sesión de la primera
    # cuenta (la administradora del equipo). Lite sin cuenta no cambia: nunca exige registrarse.
    primero = await _db(lambda c: c.execute("SELECT MIN(id) AS id FROM users").fetchone()["id"])
    if primero is not None:
        yo = await asyncio.to_thread(current_user, request)
        if not yo or yo["id"] != primero:
            return JSONResponse(status_code=403, content={"error_key": "err.register_closed"})
    if len(password) < 8:
        return JSONResponse(status_code=400, content={"error_key": "err.password_short"})

    salt = secrets.token_bytes(16)
    pwhash = await asyncio.to_thread(_hash, password, salt)      # 600k iteraciones: fuera del bucle de eventos
    cliente = _client_of(request)

    def _alta(c: sqlite3.Connection):
        # N3-021: el chequeo de arriba pudo quedar viejo durante el hash. Se revalida y se inserta en UNA transacción con
        # bloqueo de escritura (BEGIN IMMEDIATE): dos primeras altas simultáneas ya no pasan las dos.
        c.execute("BEGIN IMMEDIATE")
        if c.execute("SELECT MIN(id) AS id FROM users").fetchone()["id"] != primero:
            return "cerrado", None
        try:
            c.execute("INSERT INTO users (username, salt, pwhash, created_at) VALUES (?,?,?,?)",
                      (username, salt, pwhash, time.time()))
        except sqlite3.IntegrityError:
            return "existe", None
        user_id = c.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()["id"]
        return "ok", _open_session(c, user_id, request, cliente)

    estado, token = await _db(_alta)
    if estado == "cerrado":
        return JSONResponse(status_code=403, content={"error_key": "err.register_closed"})
    if estado == "existe":
        return JSONResponse(status_code=409, content={"error_key": "err.user_exists"})
    return JSONResponse(content={"token": token, "username": username, "plan": "free"})


@router.post("/login")
async def login(request: Request) -> JSONResponse:
    credentials = await _credentials(request)
    if credentials is None:
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_input"})
    username, password = credentials
    from weakref import WeakValueDictionary

    locks = getattr(request.app.state, "login_locks", None)
    if locks is None:
        locks = request.app.state.login_locks = WeakValueDictionary()
    lock = locks.get(username)
    if lock is None:
        lock = locks[username] = asyncio.Lock()
    async with lock:
        return await _login(request, username, password)


async def _login(request: Request, username: str, password: str) -> JSONResponse:
    if (espera := _bloqueado(username)) > 0:
        return JSONResponse(status_code=429, headers={"Retry-After": str(int(espera) + 1)},
                            content={"error_key": "err.login_locked", "retry_after": int(espera) + 1})
    row = await _db(lambda c: c.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone())
    valido = await asyncio.to_thread(_verify_or_dummy, row, password)
    if valido and _needs_rehash(row["pwhash"]):                  # migración transparente al formato nuevo
        nueva_sal = secrets.token_bytes(16)
        nuevo = await asyncio.to_thread(_hash, password, nueva_sal)
        await _db(lambda c: c.execute("UPDATE users SET salt=?, pwhash=? WHERE id=?", (nueva_sal, nuevo, row["id"])))
    if not valido:
        # Frenar la fuerza bruta SIN bloquear: time.sleep congelaba el servidor
        # entero (también las respuestas que se estaban generando).
        _anota_fallo(username)
        await asyncio.sleep(0.4)
        return JSONResponse(status_code=401, content={"error_key": "err.bad_credentials"})
    _FALLOS.pop(username, None)
    cliente = _client_of(request)

    def _abre(c: sqlite3.Connection) -> str:
        token = _open_session(c, row["id"], request, cliente)
        # Purgar sesiones caducadas de paso
        c.execute("DELETE FROM sessions WHERE expires_at < ?", (time.time(),))
        return token
    token = await _db(_abre)
    return JSONResponse(content={"token": token, "username": row["username"], "plan": row["plan"]})


@router.post("/logout")
async def logout(request: Request) -> JSONResponse:
    token = account_token(request)
    if token:
        await _db(lambda c: c.execute("DELETE FROM sessions WHERE token_hash=?", (_hash_token(token),)))
    return JSONResponse(content={"ok": True})


@router.get("/profile")
async def get_profile(request: Request) -> JSONResponse:
    user = await asyncio.to_thread(current_user, request)
    if not user:
        return JSONResponse(status_code=401, content={"error_key": "err.not_authenticated"})
    row = await _db(lambda c: c.execute("SELECT * FROM profiles WHERE user_id=?", (user["id"],)).fetchone())
    profile = {
        "display_name": (row["display_name"] if row else "") or user["username"],
        "email":        row["email"] if row else "",
        "location":     row["location"] if row else "",
        "organization": row["organization"] if row else "",
    }
    return JSONResponse(content={"profile": profile, "plan": user["plan"], "username": user["username"]})


@router.put("/profile")
async def update_profile(request: Request) -> JSONResponse:
    user = await asyncio.to_thread(current_user, request)
    if not user:
        return JSONResponse(status_code=401, content={"error_key": "err.not_authenticated"})
    body = await request.json()
    fields = {
        "display_name": str(body.get("display_name", ""))[:120],
        "email":        str(body.get("email", ""))[:200],
        "location":     str(body.get("location", ""))[:120],
        "organization": str(body.get("organization", ""))[:120],
    }
    await _db(lambda c: c.execute(
        "INSERT INTO profiles (user_id, display_name, email, location, organization, updated_at) "
        "VALUES (?,?,?,?,?,?) "
        "ON CONFLICT(user_id) DO UPDATE SET display_name=excluded.display_name, "
        "email=excluded.email, location=excluded.location, organization=excluded.organization, "
        "updated_at=excluded.updated_at",
        (user["id"], fields["display_name"], fields["email"], fields["location"],
         fields["organization"], time.time()),
    ))
    return JSONResponse(content={"success": True, "profile": fields})


# ── SEC-08: sesiones visibles, revocables y rotables; reautenticación para acciones sensibles ─────────────────────
def _sid(token_hash: str) -> str:
    """Identificador público de una sesión: un prefijo del hash guardado (no permite reconstruir el token)."""
    return token_hash[:12]


@router.get("/sessions")
async def list_sessions(request: Request) -> JSONResponse:
    user = await asyncio.to_thread(current_user, request)
    if not user:
        return JSONResponse(status_code=401, content={"error_key": "err.not_authenticated"})
    actual = _hash_token(account_token(request))
    rows = await _db(lambda c: c.execute(
        "SELECT token_hash, created_at, expires_at, client FROM sessions WHERE user_id=? AND expires_at>? "
        "ORDER BY created_at DESC", (user["id"], time.time())).fetchall())
    return JSONResponse({"sessions": [{"id": _sid(r["token_hash"]), "created_at": r["created_at"] or None,
                                       "expires_at": r["expires_at"], "client": r["client"] or "",
                                       "current": r["token_hash"] == actual} for r in rows]})


@router.delete("/sessions/{sid}")
async def revoke_session(sid: str, request: Request) -> JSONResponse:
    user = await asyncio.to_thread(current_user, request)
    if not user:
        return JSONResponse(status_code=401, content={"error_key": "err.not_authenticated"})
    if not re.fullmatch(r"[0-9a-f]{12}", sid or ""):
        return JSONResponse(status_code=400, content={"error_key": "err.invalid_input"})
    n = await _db(lambda c: c.execute("DELETE FROM sessions WHERE user_id=? AND substr(token_hash,1,12)=?",
                                      (user["id"], sid)).rowcount)
    return JSONResponse({"revoked": n})


@router.post("/sessions/rotate")
async def rotate_session(request: Request) -> JSONResponse:
    """Cambia el token de la sesión actual por uno nuevo y anula el viejo (p. ej. tras sospechar que se filtró)."""
    user = await asyncio.to_thread(current_user, request)
    if not user:
        return JSONResponse(status_code=401, content={"error_key": "err.not_authenticated"})
    viejo = _hash_token(account_token(request))
    cliente = _client_of(request)

    def _rota(c: sqlite3.Connection) -> str:
        token = _open_session(c, user["id"], request, cliente)
        c.execute("DELETE FROM sessions WHERE token_hash=?", (viejo,))
        return token
    token = await _db(_rota)
    return JSONResponse({"token": token})


_USER_LOCKS: "weakref.WeakValueDictionary[str, asyncio.Lock]" = weakref.WeakValueDictionary()


def _lock_de(username: str) -> asyncio.Lock:
    lk = _USER_LOCKS.get(username)
    if lk is None:
        lk = _USER_LOCKS[username] = asyncio.Lock()
    return lk


async def _comprueba_clave(username: str, password: str, salt: bytes, record: bytes) -> tuple[bool, float]:
    """N3-022: ÚNICO camino para confirmar la contraseña de una cuenta ya con sesión (reauth y cambio de clave). Comprueba el
    bloqueo, verifica y anota fallo/éxito en el contador compartido con login. El lock por usuario serializa los intentos:
    sin él, N peticiones en paralelo pasaban todas el «¿bloqueado?» y cada una pagaba un KDF antes de anotar su fallo.
    Devuelve (válida, segundos_de_espera); espera > 0 = bloqueado (no se ha calculado ningún hash)."""
    async with _lock_de(username):
        espera = _bloqueado(username)
        if espera > 0:
            return False, espera
        ok = await asyncio.to_thread(_verify, str(password or ""), salt, record)
        if ok:
            _FALLOS.pop(username, None)
        else:
            _anota_fallo(username)
        return ok, 0.0


async def reauth_ok(request: Request, password: str) -> bool:
    """SEC-08 paso 5: confirma la contraseña de la cuenta con la que se hace la petición (mismo bloqueo por fallos)."""
    user = await asyncio.to_thread(current_user, request)
    if not user:
        return False
    row = await _db(lambda c: c.execute("SELECT salt, pwhash FROM users WHERE id=?", (user["id"],)).fetchone())
    if not row:
        return False
    ok, _espera = await _comprueba_clave(user["username"], password, row["salt"], row["pwhash"])
    return ok


@router.post("/change-password")
async def change_password(request: Request) -> JSONResponse:
    user = await asyncio.to_thread(current_user, request)
    if not user:
        return JSONResponse(status_code=401, content={"error_key": "err.not_authenticated"})
    body = await request.json()
    current = str(body.get("current_password", ""))
    new_pw  = str(body.get("new_password", ""))
    if len(new_pw) < 8:
        return JSONResponse(status_code=400, content={"error_key": "err.new_password_short"})
    row = await _db(lambda c: c.execute("SELECT salt, pwhash FROM users WHERE id=?", (user["id"],)).fetchone())
    if not row:
        return JSONResponse(status_code=403, content={"error_key": "err.wrong_current_password"})
    ok, espera = await _comprueba_clave(user["username"], current, row["salt"], row["pwhash"])
    if espera > 0:
        return JSONResponse(status_code=429, headers={"Retry-After": str(int(espera) + 1)},
                            content={"error_key": "err.login_locked", "retry_after": int(espera) + 1})
    if not ok:
        return JSONResponse(status_code=403, content={"error_key": "err.wrong_current_password"})
    new_salt = secrets.token_bytes(16)
    new_hash = await asyncio.to_thread(_hash, new_pw, new_salt)
    token = account_token(request)

    def _cambia(c: sqlite3.Connection) -> None:
        c.execute("UPDATE users SET salt=?, pwhash=? WHERE id=?", (new_salt, new_hash, user["id"]))
        # Cerrar otras sesiones por seguridad, salvo la actual
        if token:
            c.execute("DELETE FROM sessions WHERE user_id=? AND token_hash != ?", (user["id"], _hash_token(token)))
    await _db(_cambia)
    return JSONResponse(content={"success": True})
