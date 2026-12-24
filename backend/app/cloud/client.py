"""
cloud/client.py — Cliente de Andromeda Cloud dentro de la app de escritorio.

Responsabilidades:
  - Registro y login contra el servicio cloud (cualquiera que se registre en la
    app queda registrado en el cloud).
  - Guardar la sesión y la licencia firmada en local (~/.andromeda).
  - Validar la licencia OFFLINE con la clave pública incrustada, de modo que Pro
    funcione sin conexión una vez activado.
  - Degradar con elegancia: si no hay red, se usa la última licencia válida
    guardada; si no hay licencia válida, el plan es 'free'.

La URL del servicio se toma de ANDROMEDA_CLOUD_URL (por defecto el servicio
oficial). En desarrollo se apunta a http://localhost:8787.
"""
from __future__ import annotations

from app.platform_support import paths as _paths
import os
import json
import time
from pathlib import Path

import httpx

# PERF-2 (b): PyJWT (~40 ms de import) se carga en la primera validación de licencia, no al arrancar. `jwt` sigue siendo un
# atributo del módulo (los tests lo sustituyen con monkeypatch): _NO_RESUELTO hasta la primera llamada, luego el módulo o None.
_NO_RESUELTO = object()
jwt = _NO_RESUELTO


def _jwt():
    global jwt
    if jwt is _NO_RESUELTO:
        try:
            import jwt as _pyjwt  # PyJWT
        except Exception:  # pragma: no cover
            _pyjwt = None
        jwt = _pyjwt
    return jwt

_CLOUD_DEFAULT = "https://api.andromeda.app"


def _cloud_url() -> str:
    """Auditoría 3-dic #11: el override exige https (salvo loopback: desarrollo local); si no, se ignora y se usa el servicio oficial."""
    from urllib.parse import urlsplit
    raw = os.environ.get("ANDROMEDA_CLOUD_URL", _CLOUD_DEFAULT).strip().rstrip("/")
    try:
        u = urlsplit(raw)
        host = (u.hostname or "").lower()
    except ValueError:
        return _CLOUD_DEFAULT
    if u.scheme == "https" and host:
        return raw
    if u.scheme == "http" and host in ("localhost", "127.0.0.1", "::1"):
        return raw
    return _CLOUD_DEFAULT


CLOUD_URL = _cloud_url()
_DATA_DIR = _paths.data_dir()
_SESSION_FILE = _DATA_DIR / "cloud_session.json"
_LICENSE_FILE = _DATA_DIR / "cloud_license.jwt"
_PUBKEY_FILE = Path(__file__).with_name("license_public.pem")

_TIMEOUT = 12.0


class _GuardedClient(httpx.Client):
    """Toda llamada al servicio cloud pasa por la política de red (Fase 0): visible en el panel de egress y bloqueada en modo sin red."""

    def send(self, request, **kw):
        from app.security.netpolicy import OfflineError, policy
        try:
            policy.guard("cloud-account", str(request.url))
        except OfflineError as exc:
            raise CloudError(str(exc)) from exc
        return super().send(request, **kw)


def _ensure_dir() -> None:
    _DATA_DIR.mkdir(parents=True, exist_ok=True)


# ── Sesión local ──────────────────────────────────────────────────────────────
def load_session() -> dict | None:
    try:
        return json.loads(_SESSION_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_session(data: dict) -> None:
    _ensure_dir()
    from app.platform_support.fsutil import atomic_write_json  # CORE-04: atómica y 0600 desde el primer byte (lleva el token de la nube)
    atomic_write_json(_SESSION_FILE, data)


def clear_session() -> None:
    for f in (_SESSION_FILE, _LICENSE_FILE):
        try:
            f.unlink()
        except Exception:
            pass


# ── Validación de licencia OFFLINE ──────────────────────────────────────────
def verify_local_license() -> dict | None:
    """Valida la licencia guardada con la clave pública. Devuelve el payload
    (plan, email, exp...) si es válida y no ha caducado; si no, None."""
    _m = _jwt()
    if _m is None:
        return None
    try:
        token = _LICENSE_FILE.read_text(encoding="utf-8").strip()
        pub = _PUBKEY_FILE.read_text(encoding="utf-8")
        payload = _m.decode(token, pub, algorithms=["RS256"], issuer="andromeda-cloud",
                             options={"require": ["exp", "iat"]}, leeway=0)
    except Exception:
        return None
    # SEC-08 paso 7 (límites documentados en docs/dev/sec08-licencia-y-reloj.md): `exp` se comprueba con el reloj del
    # equipo, que el usuario controla. Defensa: marca de agua del tiempo más alto visto. Si el reloj retrocede más de un
    # día respecto a ella, o la licencia dice haberse emitido en el futuro, se trata como no válida hasta sincronizar.
    ahora = time.time()
    if float(payload.get("iat", 0)) > ahora + 300:
        return None
    marca = _clock_mark()
    if marca and ahora < marca - 86400:
        return None
    if ahora > marca:
        _save_clock_mark(ahora)
    return payload


_CLOCK_FILE = _DATA_DIR / "cloud_clock.json"


def _clock_mark() -> float:
    try:
        return float(json.loads(_CLOCK_FILE.read_text(encoding="utf-8")).get("max_seen", 0))
    except (OSError, ValueError, AttributeError):
        return 0.0


def _save_clock_mark(t: float) -> None:
    try:
        from app.platform_support.fsutil import atomic_write_json
        atomic_write_json(_CLOCK_FILE, {"max_seen": t})
    except OSError:
        pass


def current_plan() -> str:
    """Plan efectivo según la licencia local válida. 'pro' o 'free'."""
    payload = verify_local_license()
    if payload and payload.get("plan") == "pro":
        return "pro"
    return "free"


# ── Llamadas al servicio ──────────────────────────────────────────────────────
def _auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def register(email: str, password: str, display_name: str = "", country: str = "") -> dict:
    """Registra al usuario en el cloud y guarda la sesión. Lanza en error."""
    with _GuardedClient(timeout=_TIMEOUT) as c:
        r = c.post(f"{CLOUD_URL}/auth/register", json={
            "email": email, "password": password,
            "display_name": display_name, "country": country,
        })
    if r.status_code >= 400:
        raise CloudError(r.json().get("detail", "Error al registrar"))
    data = r.json()
    save_session({"token": data["token"], "user": data["user"], "ts": time.time()})
    sync_license(data["token"])
    return data["user"]


def login(email: str, password: str) -> dict:
    with _GuardedClient(timeout=_TIMEOUT) as c:
        r = c.post(f"{CLOUD_URL}/auth/login", json={"email": email, "password": password})
    if r.status_code >= 400:
        raise CloudError(r.json().get("detail", "Email o contraseña incorrectos"))
    data = r.json()
    save_session({"token": data["token"], "user": data["user"], "ts": time.time()})
    sync_license(data["token"])
    return data["user"]


def logout() -> None:
    sess = load_session()
    if sess:
        try:
            with _GuardedClient(timeout=_TIMEOUT) as c:
                c.post(f"{CLOUD_URL}/auth/logout", headers=_auth_headers(sess["token"]))
        except Exception:
            pass
    clear_session()


def sync_license(token: str | None = None) -> str:
    """Descarga la licencia actual del cloud y la guarda. Devuelve el plan.
    Si no hay red, conserva la licencia local existente."""
    sess = load_session()
    tok = token or (sess["token"] if sess else None)
    if not tok:
        return "free"
    try:
        with _GuardedClient(timeout=_TIMEOUT) as c:
            r = c.get(f"{CLOUD_URL}/licenses/current", headers=_auth_headers(tok))
        if r.status_code == 200:
            data = r.json()
            if data.get("license"):
                _ensure_dir()
                from app.platform_support.fsutil import atomic_write_text
                atomic_write_text(_LICENSE_FILE, data["license"])          # CORE-04: atómica y 0600
            else:
                # Sin licencia activa → borrar la local (volvió a free)
                try:
                    _LICENSE_FILE.unlink()
                except Exception:
                    pass
    except Exception:
        # Sin red: nos quedamos con la licencia local (validación offline)
        pass
    return current_plan()


def refresh_profile() -> dict | None:
    """Revalida la sesión contra el cloud y actualiza el plan. Si el token
    caducó, limpia la sesión."""
    sess = load_session()
    if not sess:
        return None
    try:
        with _GuardedClient(timeout=_TIMEOUT) as c:
            r = c.get(f"{CLOUD_URL}/auth/me", headers=_auth_headers(sess["token"]))
        if r.status_code == 401:
            clear_session()
            return None
        if r.status_code == 200:
            user = r.json()["user"]
            sess["user"] = user
            save_session(sess)
            sync_license(sess["token"])
            return user
    except Exception:
        # Sin red: devolvemos lo guardado
        return sess.get("user")
    return sess.get("user")


def start_checkout() -> str | None:
    """Pide al cloud una URL de pago de Stripe para suscribirse a Pro."""
    sess = load_session()
    if not sess:
        return None
    with _GuardedClient(timeout=_TIMEOUT) as c:
        r = c.post(f"{CLOUD_URL}/billing/checkout", headers=_auth_headers(sess["token"]))
    if r.status_code == 200:
        return r.json().get("checkout_url")
    return None


def export_data() -> dict | None:
    """Descarga todos los datos del usuario (RGPD portabilidad)."""
    sess = load_session()
    if not sess:
        return None
    with _GuardedClient(timeout=_TIMEOUT) as c:
        r = c.get(f"{CLOUD_URL}/gdpr/export", headers=_auth_headers(sess["token"]))
    return r.json() if r.status_code == 200 else None


def delete_account() -> bool:
    """Borra la cuenta y todos los datos (RGPD olvido). Limpia la sesión local."""
    sess = load_session()
    if not sess:
        return False
    try:
        with _GuardedClient(timeout=_TIMEOUT) as c:
            r = c.delete(f"{CLOUD_URL}/gdpr/account", headers=_auth_headers(sess["token"]))
        ok = r.status_code == 200
    except Exception:
        ok = False
    if ok:
        clear_session()
    return ok


class CloudError(Exception):
    pass
