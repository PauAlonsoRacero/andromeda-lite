"""core/egress_proxy.py — AND-70: proxy local de salida con allowlist de dominios y registro, + broker de credenciales estrechas.

Para qué: el aislamiento del SO (bubblewrap) sabe «sin red» o «con toda la red», no «solo estos dominios». Este módulo
cierra el hueco para el perfil `red-limitada` en nativo (Linux/bwrap):

    proceso aislado (sin red, netns propio)
        └─ puente interno 127.0.0.1:3128 ──(socket unix montado)──► proxy en el anfitrión ──► Internet (solo dominios permitidos)

  · El proceso aislado NO tiene interfaz de red alguna: lo único alcanzable es el socket unix del proxy. Una herramienta que
    ignore las variables HTTP(S)_PROXY se queda sin red (falla cerrado), no sale por otro lado.
  · El proxy decide por NOMBRE (CONNECT host:puerto o URL absoluta), resuelve él mismo el DNS y se conecta a la IP que ha
    validado (anti-rebinding); rechaza IP literales y direcciones no públicas (loopback, privadas, link-local, metadatos
    de nube) salvo `allow_private=True` (solo para pruebas).
  · Cada decisión (permitida o denegada) queda registrada: host, puerto, método, bytes y motivo. NUNCA ruta, consulta,
    cabeceras ni cuerpo (podrían llevar secretos).
  · No inspecciona TLS (túnel CONNECT): no ve ni modifica el contenido, solo a dónde va.

Límites honestos (no es seguridad absoluta):
  · Un dominio permitido puede servir de canal de salida de datos (exfiltración) o de reenvío a otros destinos: la
    allowlist limita a DÓNDE, no QUÉ. Lo cubre AND-71, no esto.
  · Solo Linux con bubblewrap. macOS (Seatbelt) y Windows (AppContainer/Job) NO están cubiertos: `red-limitada` sigue
    negándose allí. Windows: sin verificar (ver docs/aislamiento-P72.md).
  · Interruptor `ANDROMEDA_EGRESS_PROXY=1` (por defecto DESACTIVADO: sin él `red-limitada` en nativo se niega, como antes).

La parte de proxy/puente es SOLO biblioteca estándar: el puente se ejecuta DENTRO del sandbox como script suelto
(`python egress_proxy.py --bridge <socket> <puerto> -- <orden…>`), donde el paquete `app` no existe.
"""
from __future__ import annotations

import atexit
import base64
import collections
import ipaddress
import os
import re
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

BRIDGE_PORT = 3128                                   # puerto del puente DENTRO del sandbox (su propio netns)
SANDBOX_SOCK = "/tmp/.andromeda-egress.sock"         # nosec B108 — ruta DENTRO del sandbox (tmpfs), no del anfitrión
SANDBOX_BRIDGE = "/tmp/.andromeda-egress-bridge.py"  # nosec B108 — idem
DEFAULT_PORTS = (443, 80)
_MAX_HEAD = 16 * 1024
_HEAD_DEADLINE = 15.0                                # ola6-A: plazo TOTAL para recibir la cabecera (antes cada recv() reiniciaba el plazo: slowloris)
MAX_CONNECTIONS = 64                                 # ola6-A: conexiones simultáneas por proxy (un proceso aislado no agota hilos/fds del anfitrión)
_IDLE = 60.0
_DOMAIN = re.compile(r"^(\*\.)?[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")
_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")


def enabled() -> bool:
    """Interruptor: ANDROMEDA_EGRESS_PROXY=1 permite `red-limitada` en nativo (bwrap) vía proxy. Por defecto, NO."""
    return os.environ.get("ANDROMEDA_EGRESS_PROXY", "").strip().lower() in ("1", "true", "yes")


def bridge_script() -> Path:
    return Path(__file__).resolve()


# ── política ────────────────────────────────────────────────────────────────
def normalize_host(host: str) -> str | None:
    h = (host or "").strip().lower().rstrip(".")
    if not h or len(h) > 253 or not h.isascii() or any(c in h for c in " /\\@:?#\x00"):
        return None
    return h


def _is_ip_literal(h: str) -> bool:
    try:
        ipaddress.ip_address(h.strip("[]"))
        return True
    except ValueError:
        return False


class EgressPolicy:
    """Allowlist de dominios. `ejemplo.com` = solo ese nombre; `*.ejemplo.com` = sus subdominios (no el apex)."""

    def __init__(self, domains, ports=DEFAULT_PORTS, allow_private: bool = False):
        doms = []
        for d in domains or ():
            d = str(d).strip().lower()
            if not _DOMAIN.match(d):
                raise ValueError(f"dominio no válido: {d[:60]}")
            doms.append(d)
        self.domains = tuple(sorted(set(doms)))
        self.ports = tuple(int(p) for p in ports)
        self.allow_private = bool(allow_private)

    def check(self, host: str, port: int) -> tuple[bool, str]:
        h = normalize_host(host)
        if h is None:
            return False, "host_invalido"
        if _is_ip_literal(h):
            return False, "ip_literal"
        if port not in self.ports:
            return False, "puerto_no_permitido"
        for d in self.domains:
            if d.startswith("*."):
                if h.endswith(d[1:]) and len(h) > len(d) - 1:
                    return True, "ok"
            elif h == d:
                return True, "ok"
        return False, "dominio_no_permitido"


def _public(ip: str) -> bool:
    try:
        from app.core.safe_fetch import ip_permitida          # auditoría 3-dic #8: misma regla que safe_fetch (NAT64, ::a.b.c.d, mapeadas)
        return bool(ip_permitida(ip))
    except ValueError:
        return False


# ── proxy (anfitrión) ───────────────────────────────────────────────────────
def _read_head(conn: socket.socket) -> tuple[bytes, bytes] | None:
    buf = b""
    limite = time.monotonic() + _HEAD_DEADLINE
    while b"\r\n\r\n" not in buf:
        if len(buf) > _MAX_HEAD:
            return None
        restante = limite - time.monotonic()
        if restante <= 0:
            return None
        conn.settimeout(restante)
        try:
            chunk = conn.recv(4096)
        except TimeoutError:
            return None
        if not chunk:
            return None
        buf += chunk
    head, _, rest = buf.partition(b"\r\n\r\n")
    return head, rest


def _split_hostport(s: str, default: int) -> tuple[str, int] | None:
    s = s.strip()
    if s.startswith("["):                              # IPv6 literal: se rechazará por ip_literal; solo se analiza
        end = s.find("]")
        if end < 0:
            return None
        host, rest = s[1:end], s[end + 1:]
        port = rest[1:] if rest.startswith(":") else ""
    else:
        host, _, port = s.partition(":")
    try:
        return host, int(port) if port else default
    except ValueError:
        return None


class EgressProxy:
    """Proxy HTTP(S) por CONNECT / URL absoluta con allowlist. `start()` abre un socket unix (para el sandbox);
    `start_tcp()` escucha en 127.0.0.1 (pruebas / procesos del anfitrión). `records` guarda las últimas decisiones."""

    def __init__(self, domains, *, component: str = "", sock_path: str | None = None, ports=DEFAULT_PORTS,
                 allow_private: bool = False, resolver=None, audit_log=None, max_records: int = 1000, masks=None):
        self.policy = EgressPolicy(domains, ports, allow_private)
        self.masks = masks                           # CC-19: core.credential_mask.MaskTable (sustitución solo en HTTP simple)
        self.component = component
        self.sock_path = sock_path
        self._resolver = resolver or self._resolve
        self._audit = audit_log
        self.records: collections.deque = collections.deque(maxlen=max_records)
        self._lock = threading.Lock()
        self._listener: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._tmpdir: str | None = None
        self._stop = threading.Event()
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self.port: int | None = None

    # -- ciclo de vida
    def start(self) -> EgressProxy:
        if self._listener:
            return self
        if os.name == "nt":
            raise OSError("socket unix no disponible en Windows (sin verificar)")
        if self.sock_path is None:
            self._tmpdir = tempfile.mkdtemp(prefix="andegr")        # 0700; ruta corta (límite ~108 de AF_UNIX)
            self.sock_path = os.path.join(self._tmpdir, "p.sock")
        ls = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        ls.bind(self.sock_path)
        os.chmod(self.sock_path, 0o600)
        ls.listen(64)
        self._begin(ls)
        return self

    def start_tcp(self) -> EgressProxy:
        ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        ls.bind(("127.0.0.1", 0))
        ls.listen(64)
        self.port = ls.getsockname()[1]
        self._begin(ls)
        return self

    def _begin(self, ls: socket.socket) -> None:
        self._listener = ls
        self._thread = threading.Thread(target=self._accept, name="egress-proxy", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        ls, self._listener = self._listener, None
        if ls:
            try:
                ls.close()
            except OSError:
                pass
        if self.sock_path:
            try:
                os.unlink(self.sock_path)
            except OSError:
                pass
        if self._tmpdir:
            try:
                os.rmdir(self._tmpdir)
            except OSError:
                pass
            self._tmpdir = None

    def _accept(self) -> None:
        while not self._stop.is_set():
            try:
                c, _ = self._listener.accept()          # type: ignore[union-attr]
            except (OSError, AttributeError):
                return
            if not self._slots.acquire(blocking=False):      # ola6-A: tope de conexiones simultáneas
                self._log("?", "?", 0, False, "demasiadas_conexiones")
                self._deny(c, 503, "demasiadas_conexiones")
                try:
                    c.close()
                except OSError:
                    pass
                continue
            threading.Thread(target=self._serve_slot, args=(c,), daemon=True).start()

    def _serve_slot(self, conn: socket.socket) -> None:
        try:
            self._serve(conn)
        finally:
            self._slots.release()

    # -- registro
    def _log(self, method: str, host: str, port: int, ok: bool, reason: str, up: int = 0, down: int = 0, ms: float = 0.0) -> None:
        h = normalize_host(host) or "?"
        rec = {"ts": round(time.time(), 3), "component": self.component, "method": method, "host": h[:253], "port": int(port),
               "decision": "allow" if ok else "deny", "reason": reason, "bytes_up": up, "bytes_down": down}
        with self._lock:
            self.records.append(rec)
        if self._audit is not None:
            try:
                self._audit.record(self.component or "egress", "egress", {"host": rec["host"], "port": rec["port"], "method": method},
                                   ms, ok, up + down, decision=rec["decision"], reason=reason)
            except Exception:                           # noqa: BLE001 — el registro nunca rompe el proxy
                pass

    def decisions(self) -> list[dict]:
        with self._lock:
            return list(self.records)

    # -- DNS: lo resuelve el proxy, no el proceso aislado
    @staticmethod
    def _resolve(host: str, port: int) -> list[str]:
        return [ai[4][0] for ai in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]

    def _connect(self, host: str, port: int) -> tuple[socket.socket | None, str]:
        try:
            ips = self._resolver(host, port)
        except OSError:
            return None, "dns_fallo"
        if not self.policy.allow_private:
            ips = [i for i in ips if _public(i)]
            if not ips:
                return None, "ip_no_publica"
        last = "conexion_fallo"
        for ip in ips:
            try:
                return socket.create_connection((ip, port), timeout=10), "ok"   # a la IP ya validada, no al nombre
            except OSError:
                last = "conexion_fallo"
        return None, last

    # -- conexión
    def _serve(self, conn: socket.socket) -> None:
        t0 = time.time()
        try:
            conn.settimeout(15)
            got = _read_head(conn)
            if got is None:
                return
            head, rest = got
            lines = head.split(b"\r\n")
            try:
                method, target, _ver = lines[0].decode("latin-1").split(" ", 2)
            except ValueError:
                self._log("?", "?", 0, False, "peticion_invalida")
                self._deny(conn, 400, "peticion_invalida")
                return
            if method == "CONNECT":
                hp, path = _split_hostport(target, 443), None
            else:
                m = re.match(r"^http://([^/\s?#]+)(/[^\s]*)?$", target, re.I)
                hp = _split_hostport(m.group(1).rsplit("@", 1)[-1], 80) if m else None
                path = (m.group(2) or "/") if m else None
            if hp is None or (method != "CONNECT" and path is None):
                self._log(method, "?", 0, False, "destino_invalido")
                self._deny(conn, 400, "destino_invalido")
                return
            host, port = hp
            ok, why = self.policy.check(host, port)
            if not ok:
                self._log(method, host, port, False, why, ms=(time.time() - t0) * 1000)
                self._deny(conn, 403, why)
                return
            up_sock, why = self._connect(normalize_host(host) or host, port)
            if up_sock is None:
                self._log(method, host, port, False, why, ms=(time.time() - t0) * 1000)
                self._deny(conn, 502, why)
                return
            with up_sock:
                if method == "CONNECT":
                    conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                    first = rest
                else:                                   # reenvío HTTP simple: forma de origen y sin cabeceras de proxy
                    hdrs = [x for x in lines[1:] if not x.lower().startswith((b"proxy-", b"connection:", b"keep-alive"))]
                    first = (f"{method} {path} HTTP/1.1".encode() + b"\r\n" + b"\r\n".join(hdrs + [b"Connection: close"])
                             + b"\r\n\r\n" + rest)
                    if self.masks is not None:           # CC-19: marcador → valor real, solo hacia sus destinos; si no, se deniega
                        first, problemas = self.masks.substitute(first, host)
                        if problemas:
                            self._log(method, host, port, False, problemas[0], ms=(time.time() - t0) * 1000)
                            self._deny(conn, 403, problemas[0])
                            return
                up_b, down_b = _pipe(conn, up_sock, first)
            self._log(method, host, port, True, "ok", up_b, down_b, (time.time() - t0) * 1000)
        except (OSError, ValueError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    @staticmethod
    def _deny(conn: socket.socket, code: int, why: str) -> None:
        body = f"egress denegado: {why}\n".encode()
        txt = {400: "Bad Request", 403: "Forbidden", 502: "Bad Gateway", 503: "Service Unavailable"}.get(code, "Error")
        try:
            conn.sendall(f"HTTP/1.1 {code} {txt}\r\nContent-Type: text/plain\r\nContent-Length: {len(body)}\r\n"
                         "Connection: close\r\n\r\n".encode() + body)
        except OSError:
            pass


def _pipe(a: socket.socket, b: socket.socket, first: bytes = b"") -> tuple[int, int]:
    """Copia bytes en ambos sentidos hasta cierre o inactividad. Devuelve (a→b, b→a)."""
    up = down = 0
    if first:
        b.sendall(first)
        up += len(first)
    a.settimeout(None)
    b.settimeout(None)
    last = time.time()
    while True:
        r, _, _ = select.select([a, b], [], [], 5.0)
        if not r:
            if time.time() - last > _IDLE:
                break
            continue
        last = time.time()
        for s in r:
            try:
                data = s.recv(65536)
            except OSError:
                return up, down
            if not data:
                return up, down
            try:
                (b if s is a else a).sendall(data)
            except OSError:
                return up, down
            if s is a:
                up += len(data)
            else:
                down += len(data)
    return up, down


# ── registro de proxies por componente (anfitrión) ──────────────────────────
_REG: dict[str, EgressProxy] = {}
_REG_LOCK = threading.Lock()


def ensure_proxy(component: str, domains, *, audit_log=None, **kw) -> EgressProxy:
    """Proxy único por componente; si cambian sus dominios se sustituye. Se detienen en `stop_all()` (y al salir)."""
    want = tuple(sorted({str(d).strip().lower() for d in domains}))
    with _REG_LOCK:
        cur = _REG.get(component)
        if cur is not None and cur.policy.domains == want and cur._listener:
            return cur
        if cur is not None:
            cur.stop()
        p = EgressProxy(domains, component=component, audit_log=audit_log, **kw).start()
        _REG[component] = p
        return p


def stop_component(component: str) -> None:
    """Detiene solo el proxy de un componente (p. ej. `tool:run_command`), sin tocar los de los demás."""
    with _REG_LOCK:
        p = _REG.pop(component, None)
    if p is not None:
        p.stop()


def stop_all() -> None:
    with _REG_LOCK:
        for p in _REG.values():
            p.stop()
        _REG.clear()


atexit.register(stop_all)


# ── puente (DENTRO del sandbox; solo stdlib) ────────────────────────────────
def _bridge_serve(sock_path: str, port: int, ready: threading.Event) -> None:
    ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    ls.bind(("127.0.0.1", port))
    ls.listen(64)
    ready.set()

    def one(c: socket.socket) -> None:
        try:
            u = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            u.connect(sock_path)
        except OSError:
            c.close()
            return
        with c, u:
            _pipe(c, u)

    while True:
        try:
            c, _ = ls.accept()
        except OSError:
            return
        threading.Thread(target=one, args=(c,), daemon=True).start()


def bridge_main(argv: list[str]) -> int:
    """`<socket> <puerto> -- <orden…>`: levanta el puente en 127.0.0.1:<puerto>, ejecuta la orden con las variables de
    proxy puestas (solo apuntan al puente) y devuelve su código de salida."""
    try:
        sock_path, port, sep = argv[0], int(argv[1]), argv[2]
        cmd = argv[3:]
        if sep != "--" or not cmd:
            raise ValueError
    except (IndexError, ValueError):
        sys.stderr.write("uso: egress_proxy.py --bridge <socket> <puerto> -- <orden…>\n")
        return 2
    ready = threading.Event()
    threading.Thread(target=_bridge_serve, args=(sock_path, port, ready), daemon=True).start()
    if not ready.wait(5):
        sys.stderr.write("puente: no pudo abrir el puerto local\n")
        return 3
    url = f"http://127.0.0.1:{port}"
    env = dict(os.environ)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env[k] = url
    env["NO_PROXY"] = env["no_proxy"] = ""
    try:
        return subprocess.call(cmd, env=env)
    except OSError as exc:
        sys.stderr.write(f"puente: no se pudo lanzar la orden ({type(exc).__name__})\n")
        return 127


def bridge_prefix(bridge_python: str | None = None) -> list[str]:
    """Prefijo de la orden DENTRO del sandbox (rutas internas fijas montadas por `sandbox._bwrap_args`)."""
    return [bridge_python or sys.executable, SANDBOX_BRIDGE, "--bridge", SANDBOX_SOCK, str(BRIDGE_PORT), "--"]


# ── broker de credenciales de alcance estrecho ──────────────────────────────
@dataclass(frozen=True)
class ScopedGrant:
    """Credencial emitida para UN host, UNA clase de uso y con caducidad. El valor no aparece en repr/str ni en el registro."""
    ref: str
    host: str
    kind: str
    expires_at: float
    _env: dict = field(repr=False, compare=False, default_factory=dict)

    def valid(self, now: float | None = None) -> bool:
        return (time.time() if now is None else now) < self.expires_at

    def env(self, now: float | None = None) -> dict:
        """Variables a AÑADIR al entorno mínimo del proceso (nunca os.environ completo). Falla si ha caducado."""
        if not self.valid(now):
            from app.security.credentials import CredentialError
            raise CredentialError("expired")
        return dict(self._env)

    def summary(self) -> dict:                          # para registro/UI: sin valores
        return {"ref": self.ref, "host": self.host, "kind": self.kind, "expires_at": self.expires_at,
                "vars": sorted(self._env)}


def issue_scoped(broker, ref: str, *, decision, host: str, allowed_domains, kind: str = "git", env_name: str | None = None,
                 ttl: float = 300.0, git_user: str = "x-access-token", binding: str | None = None,
                 clock=time.time, masks=None) -> ScopedGrant:
    """Emite una credencial de alcance estrecho para usar DENTRO del sandbox.

    · Exige decisión «allow» del pipeline de permisos y pasa por `Broker.resolve` (revocación, caducidad, vinculación).
    · Solo si `host` está en la allowlist del componente (si no, no podría salir y sería una credencial inútil y expuesta).
    · kind «git»: UNA cabecera `Authorization` limitada por URL (`http.https://<host>/.extraheader` vía GIT_CONFIG_*): git
      solo la envía a ese host. kind «api»: UNA variable `env_name` (p. ej. GITHUB_TOKEN).
    · Caduca en `ttl` s (tope 1 h). El valor viaja por entorno (no por argv) y se registra como «vivo» para redactarlo.
    Honestidad: dentro del sandbox cualquier código del proceso puede leer esa variable y usarla contra ese host mientras
    dure; el alcance real lo da también el propio token (usa tokens de permisos mínimos en el proveedor)."""
    from app.security import credentials as cr
    h = normalize_host(host)
    if h is None or _is_ip_literal(h):
        raise cr.CredentialError("denied", "host no válido")
    if not EgressPolicy(allowed_domains).check(h, 443)[0]:
        raise cr.CredentialError("denied", "host fuera de la allowlist")
    if kind not in ("git", "api"):
        raise cr.CredentialError("denied", "tipo de credencial desconocido")
    if kind == "api" and not (env_name and _ENV_NAME.match(env_name)):
        raise cr.CredentialError("denied", "nombre de variable no válido")
    if kind == "git" and not re.match(r"^[A-Za-z0-9._-]{1,64}$", git_user):
        raise cr.CredentialError("denied", "usuario no válido")
    value = broker.resolve(ref, decision=decision, binding=binding, destination=h)
    ttl = max(1.0, min(float(ttl), 3600.0))
    if masks is not None:                                 # CC-19: el proceso aislado recibe un MARCADOR; el proxy pone el valor real
        if kind != "api":
            raise cr.CredentialError("denied", "enmascarado solo para «api» (git va por HTTPS y el proxy no termina TLS)")
        env = {str(env_name): masks.add(value, [h])}
        return ScopedGrant(ref, h, kind, clock() + ttl, env)
    if kind == "git":
        tok = base64.b64encode(f"{git_user}:{value}".encode()).decode()
        cr.remember_live(tok)
        env = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"http.https://{h}/.extraheader",
               "GIT_CONFIG_VALUE_0": f"Authorization: Basic {tok}", "GIT_TERMINAL_PROMPT": "0"}
    else:
        env = {str(env_name): value}
    return ScopedGrant(ref, h, kind, clock() + ttl, env)


# ── cableado: variables de un ScopedGrant hacia un entorno aislado ──────────
_ENV_DENY = re.compile(r"^(PATH|HOME|SHELL|IFS|ENV|BASH_ENV|CDPATH|PWD|OLDPWD|TMPDIR|LANG|LC_.*|LD_.*|DYLD_.*|PYTHON.*|NODE_OPTIONS|"
                       r"PERL5?LIB|RUBY.*|GIT_(EXEC_PATH|SSH(_COMMAND)?|ASKPASS|PROXY_COMMAND|EXTERNAL_DIFF|PAGER|EDITOR)|"
                       r"(HTTPS?|ALL|NO)_PROXY|SSL_CERT_.*|CURL_CA_BUNDLE|REQUESTS_CA_BUNDLE)$", re.I)
_ENV_OK_GIT = re.compile(r"^(GIT_CONFIG_COUNT|GIT_CONFIG_KEY_\d{1,2}|GIT_CONFIG_VALUE_\d{1,2}|GIT_TERMINAL_PROMPT)$")


def grant_env(grants, domains, now: float | None = None) -> dict:
    """Variables que se pueden AÑADIR a un entorno limpio a partir de `ScopedGrant`. Solo pasan las que cumplen TODO:
    credencial vigente, host dentro de la allowlist, nombre `[A-Z][A-Z0-9_]+` fuera de la lista negra (PATH, LD_*, PYTHON*,
    proxies…; para `git` solo las claves GIT_CONFIG_*), y valor sin caracteres de control. Si algo no cumple se lanza
    CredentialError (nada de entrega parcial). Nunca se lee os.environ."""
    from app.security.credentials import CredentialError
    out: dict[str, str] = {}
    pol = EgressPolicy(domains)
    for g in grants or ():
        if not g.valid(now):
            raise CredentialError("expired")
        if not pol.check(g.host, 443)[0]:
            raise CredentialError("denied", "host fuera de la allowlist")
        for k, v in g.env(now).items():
            if not _ENV_NAME.match(k) or (g.kind == "git" and not _ENV_OK_GIT.match(k)) or \
                    (g.kind != "git" and _ENV_DENY.match(k)):
                raise CredentialError("denied", "variable no permitida")
            if not isinstance(v, str) or any(ord(c) < 32 or c == "\x7f" for c in v):
                raise CredentialError("denied", "valor no válido")
            if k in out:
                raise CredentialError("denied", "variable duplicada")
            out[k] = v
    return out


def credential_broker():
    """Broker real (core/credentials.Broker) con su archivo de metadatos propio y el almacén seguro como fuente de valores."""
    from app.security.credentials import Broker
    from app.platform_support.paths import data_dir
    return Broker(Path(data_dir()) / "egress_credentials.json")


def build_grants(specs, decision, allowed_domains, *, broker=None, masks=None) -> list[ScopedGrant]:
    """Emite `ScopedGrant` para cada especificación {ref, host, kind?, env_name?, ttl?}. Sin decisión «allow» no se consulta
    el broker (CredentialError «denied»). Las especificaciones las fija la sesión/el usuario, nunca el modelo."""
    from app.security.credentials import CredentialError
    if not specs:
        return []
    if getattr(decision, "kind", getattr(decision, "action", decision)) != "allow":
        raise CredentialError("denied")
    broker = broker or credential_broker()
    out = []
    for sp in specs:
        if not isinstance(sp, dict) or not sp.get("ref") or not sp.get("host"):
            raise CredentialError("denied", "especificación no válida")
        out.append(issue_scoped(broker, str(sp["ref"]), decision="allow", host=str(sp["host"]), allowed_domains=allowed_domains,
                                kind="api" if masks is not None else str(sp.get("kind", "git")), env_name=sp.get("env_name"),
                                ttl=float(sp.get("ttl", 300.0)), masks=masks))                 # CC-19: con `masks`, solo «api» (HTTP simple)
    return out


if __name__ == "__main__":                              # puente dentro del sandbox
    if len(sys.argv) > 1 and sys.argv[1] == "--bridge":
        sys.exit(bridge_main(sys.argv[2:]))
    sys.stderr.write("este módulo no se ejecuta directamente salvo con --bridge\n")
    sys.exit(2)
