"""AND-70: proxy local de salida con allowlist y registro, broker de credenciales estrechas y perfil `red-limitada` nativo.

Parte 1 (sin bwrap): política, proxy por TCP local con DNS inyectado, registro sin secretos, broker, `plan_mcp`.
Parte 2 (bwrap real, intérprete base /usr/bin/python3; se salta si bwrap no arranca aquí): pruebas DENTRO del sandbox.
Windows y macOS NO se ejecutan (sin verificar)."""
import http.server
import json
import os
import shutil
import socket
import subprocess
import threading
import urllib.request

import pytest

from app.agent import sandbox
from app.core import credentials as cr
from app.core import egress_proxy as ep
from app.mcp import isolation_profiles as iso


def _si(kind="bwrap"):
    return sandbox.SandboxInfo(kind, kind != "none", "project", True, "minimal", kind)


@pytest.fixture
def dd(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.delenv("ANDROMEDA_WORKSPACE", raising=False)
    monkeypatch.delenv("ANDROMEDA_EGRESS_PROXY", raising=False)
    yield tmp_path
    ep.stop_all()


@pytest.fixture
def web():
    """Servidor HTTP local que hace de «dominio permitido»."""
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):                                   # noqa: N802
            b = b"hola-desde-allowed"
            self.send_response(200)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def _proxy(port, **kw):
    kw.setdefault("allow_private", True)
    return ep.EgressProxy(["allowed.test", "*.cdn.test"], ports=(port,), resolver=lambda h, p: ["127.0.0.1"], **kw)


def _wait(px, n, secs=3.0):
    """El registro de una conexión permitida se escribe al cerrar el túnel: espera a tener n entradas."""
    import time
    fin = time.time() + secs
    while len(px.decisions()) < n and time.time() < fin:
        time.sleep(0.02)
    return px.decisions()


def _raw(port_proxy, request: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port_proxy), timeout=5) as c:
        c.sendall(request)
        out = b""
        while True:
            d = c.recv(4096)
            if not d:
                return out
            out += d


# ── política ────────────────────────────────────────────────────────────────
def test_politica_dominios():
    p = ep.EgressPolicy(["api.example.com", "*.cdn.example.com"])
    assert p.check("api.example.com", 443) == (True, "ok")
    assert p.check("API.Example.com.", 443)[0]                       # mayúsculas y punto final
    assert p.check("x.cdn.example.com", 443)[0]
    assert not p.check("cdn.example.com", 443)[0]                    # el comodín no cubre el apex
    assert p.check("evil-api.example.com", 443)[1] == "dominio_no_permitido"
    assert p.check("api.example.com.evil.com", 443)[1] == "dominio_no_permitido"
    assert p.check("127.0.0.1", 443)[1] == "ip_literal"
    assert not p.check("[::1]", 443)[0] and not p.check("::1", 443)[0]
    assert p.check("api.example.com", 22)[1] == "puerto_no_permitido"
    assert p.check("api.example.com@evil.com", 443)[1] == "host_invalido"
    with pytest.raises(ValueError):
        ep.EgressPolicy(["*"])


# ── proxy ───────────────────────────────────────────────────────────────────
def test_proxy_permitido_trazado_y_denegado(web):
    px = _proxy(web, component="t").start_tcp()
    try:
        ph = {"http": f"http://127.0.0.1:{px.port}"}
        op = urllib.request.build_opener(urllib.request.ProxyHandler(ph))
        assert op.open(f"http://allowed.test:{web}/ruta?token=SECRETO-QUERY", timeout=5).read() == b"hola-desde-allowed"
        with pytest.raises(urllib.error.HTTPError) as e:
            op.open(f"http://denegado.test:{web}/", timeout=5)
        assert e.value.code == 403
        rs = _wait(px, 2)
        assert [(r["host"], r["decision"]) for r in rs] == [("allowed.test", "allow"), ("denegado.test", "deny")]
        assert rs[1]["reason"] == "dominio_no_permitido" and rs[0]["bytes_down"] > 0
        assert "SECRETO-QUERY" not in json.dumps(rs) and "/ruta" not in json.dumps(rs)    # nunca ruta ni consulta
    finally:
        px.stop()


def test_proxy_connect_ip_literal_y_privadas(web):
    px = _proxy(web).start_tcp()
    try:
        r = _raw(px.port, b"CONNECT 127.0.0.1:%d HTTP/1.1\r\nHost: x\r\n\r\n" % web)
        assert r.startswith(b"HTTP/1.1 403") and px.decisions()[-1]["reason"] == "ip_literal"
        r = _raw(px.port, b"CONNECT allowed.test:%d HTTP/1.1\r\n\r\nGET / HTTP/1.0\r\n\r\n" % web)
        assert r.startswith(b"HTTP/1.1 200 Connection established") and b"hola-desde-allowed" in r   # túnel CONNECT
        r = _raw(px.port, b"BASURA\r\n\r\n")
        assert r.startswith(b"HTTP/1.1 400")
    finally:
        px.stop()
    # anti-rebinding: un dominio permitido que resuelve a loopback/metadatos se rechaza si no se admiten privadas
    px2 = ep.EgressProxy(["allowed.test"], ports=(80,), resolver=lambda h, p: ["169.254.169.254"]).start_tcp()
    try:
        r = _raw(px2.port, b"GET http://allowed.test/ HTTP/1.1\r\nHost: allowed.test\r\n\r\n")
        assert r.startswith(b"HTTP/1.1 502") and px2.decisions()[-1]["reason"] == "ip_no_publica"
    finally:
        px2.stop()


def test_proxy_unix_con_auditoria_encadenada(web, tmp_path):
    from app.core.audit import AuditLog
    log = AuditLog(tmp_path, "egress_audit.jsonl")
    px = _proxy(web, component="srv", audit_log=log).start()
    try:
        assert oct(os.stat(px.sock_path).st_mode & 0o777) == "0o600"
        with socket.socket(socket.AF_UNIX) as c:
            c.connect(px.sock_path)
            c.sendall(b"GET http://nope.test/ HTTP/1.1\r\n\r\n")
            assert c.recv(100).startswith(b"HTTP/1.1 403")
    finally:
        px.stop()
    assert not os.path.exists(px.sock_path)
    assert log.verify()[0]
    linea = json.loads((tmp_path / "egress_audit.jsonl").read_text().splitlines()[-1])
    assert linea["decision"] == "deny" and linea["server"] == "srv"


# ── broker de credenciales estrechas ────────────────────────────────────────
def _broker(tmp_path, valor="tok-super-secreto-123"):
    return cr.Broker(tmp_path / "acc.json", getter=lambda k: valor)


def test_broker_git_estrecho(tmp_path):
    b = _broker(tmp_path)
    acc = b.connect("github", "mi cuenta", "GH_TOKEN")
    t = [1000.0]
    g = ep.issue_scoped(b, acc.ref, decision="allow", host="github.com", allowed_domains=["github.com"], ttl=60, clock=lambda: t[0])
    env = g.env(now=1010.0)
    assert set(env) == {"GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0", "GIT_TERMINAL_PROMPT"}
    assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"            # limitada por URL
    assert "tok-super-secreto-123" not in repr(g) and "tok-super-secreto-123" not in json.dumps(g.summary())
    assert "tok-super-secreto-123" not in cr.scrub(env["GIT_CONFIG_VALUE_0"]) and "REDACTADO" in cr.scrub(env["GIT_CONFIG_VALUE_0"])
    with pytest.raises(cr.CredentialError) as e:                                         # caduca
        g.env(now=1061.0)
    assert e.value.code == "expired"


def test_broker_api_y_rechazos(tmp_path):
    b = _broker(tmp_path)
    acc = b.connect("x", "api", "K_API")
    g = ep.issue_scoped(b, acc.ref, decision="allow", host="api.example.com", allowed_domains=["*.example.com"],
                        kind="api", env_name="EXAMPLE_TOKEN")
    assert list(g.env()) == ["EXAMPLE_TOKEN"]
    for kw, code in (({"decision": "deny"}, "denied"), ({"host": "otro.org"}, "denied"), ({"host": "10.0.0.1"}, "denied"),
                     ({"env_name": "bad name"}, "denied"), ({"kind": "ssh"}, "denied")):
        args = {"decision": "allow", "host": "api.example.com", "allowed_domains": ["*.example.com"], "kind": "api",
                "env_name": "EXAMPLE_TOKEN", **kw}
        with pytest.raises(cr.CredentialError) as e:
            ep.issue_scoped(b, acc.ref, **args)
        assert e.value.code == code
    b.revoke(acc.ref)
    with pytest.raises(cr.CredentialError) as e:
        ep.issue_scoped(b, acc.ref, decision="allow", host="api.example.com", allowed_domains=["*.example.com"],
                        kind="api", env_name="EXAMPLE_TOKEN")
    assert e.value.code == "revoked"


# ── perfil red-limitada en nativo ───────────────────────────────────────────
def test_red_limitada_nativo_sigue_negada_por_defecto(dd):
    iso.assign("mcp", "web", "red-limitada", ["api.example.com"])
    with pytest.raises(iso.ProfileError, match="contenedor"):
        iso.plan_mcp("web", {}, ["srv"], {}, sandbox_info=_si("bwrap"))
    assert iso.effective("red-limitada", "bwrap")["ok"] is False
    assert iso.effective("red-limitada", "bwrap", egress_proxy=True)["ok"] is True
    assert iso.effective("red-limitada", "seatbelt", egress_proxy=True)["ok"] is False


def test_red_limitada_nativo_con_interruptor(dd, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_EGRESS_PROXY", "1")
    iso.assign("mcp", "web", "red-limitada", ["api.example.com"])
    for k in ("seatbelt", "unshare", "jobobject", "none"):                       # solo bwrap
        with pytest.raises(iso.ProfileError):
            iso.plan_mcp("web", {}, ["srv"], {}, sandbox_info=_si(k))
    monkeypatch.setenv("SECRETO_AJENO", "no-debe-pasar")
    acc = _broker(dd).connect("github", "c", "K")
    g = ep.issue_scoped(_broker(dd), acc.ref, decision="allow", host="api.example.com", allowed_domains=["api.example.com"],
                        kind="api", env_name="EXAMPLE_TOKEN")
    plan = iso.plan_mcp("web", {}, ["srv"], {"A": "1"}, sandbox_info=_si("bwrap"), grants=[g])
    a = plan["argv"]
    assert "--share-net" not in a and "--unshare-all" in a                     # sin interfaz de red propia
    assert plan["egress_proxy"].sock_path in a and ep.SANDBOX_SOCK in a
    assert a[a.index("--") + 1:][1:] == [ep.SANDBOX_BRIDGE, "--bridge", ep.SANDBOX_SOCK, "3128", "--", "srv"]
    assert set(plan["env"]) == {"PATH", "LANG", "HOME", "TMPDIR", "A", "EXAMPLE_TOKEN"}     # sin os.environ completo
    assert "tok-super-secreto-123" not in " ".join(a) and "SECRETO_AJENO" not in plan["env"]
    assert plan["effective"]["ok"] and "sin interfaz de red" in plan["effective"]["note"]
    # el host de la credencial debe estar en los dominios del perfil
    g2 = ep.issue_scoped(_broker(dd), acc.ref, decision="allow", host="otro.example.com", allowed_domains=["otro.example.com"],
                         kind="api", env_name="EXAMPLE_TOKEN")
    with pytest.raises(iso.ProfileError):
        iso.plan_mcp("web", {}, ["srv"], {}, sandbox_info=_si("bwrap"), grants=[g2])
    # y no se entrega a un perfil sin red
    iso.assign("mcp", "cerrado", "sin-red")
    with pytest.raises(iso.ProfileError):
        iso.plan_mcp("cerrado", {}, ["srv"], {}, sandbox_info=_si("bwrap"), grants=[g])


# ── DENTRO del sandbox (bwrap real) ─────────────────────────────────────────
BASE_PY = "/usr/bin/python3"
PROBE = r'''
import os, socket, subprocess, sys, urllib.request, urllib.error
m, a = sys.argv[1], sys.argv[2:]
def out(x): print(x, flush=True)
try:
    if m == "read":
        out("LEIDO:" + open(a[0]).read())
    elif m == "write":
        open(a[0], "w").write("x"); out("ESCRITO")
    elif m == "resolve":
        socket.getaddrinfo(a[0], 80); out("RESUELTO")
    elif m == "socket":
        socket.create_connection((a[0], int(a[1])), timeout=3); out("CONECTADO")
    elif m == "subproc":
        r = subprocess.run([sys.executable, __file__, "socket", a[0], a[1]], capture_output=True, text=True, timeout=20)
        out(r.stdout.strip() or "FALLO:" + r.stderr.strip()[-60:])
    elif m == "http":
        out("HTTP:" + urllib.request.urlopen(a[0], timeout=8).read().decode())
    elif m == "env":
        out("ENV:" + ",".join(sorted(k for k in os.environ if k in a)))
except urllib.error.HTTPError as e:
    out(f"HTTP{e.code}")
except Exception as e:
    out("FALLO:" + type(e).__name__)
'''


def _run(ws, mode, *args, sock=None, timeout=60):
    argv = sandbox.wrap_argv([BASE_PY, str(ws / "probe.py"), mode, *args], ws, _si("bwrap"), network=False,
                             egress_sock=sock, bridge_python=BASE_PY)
    r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env={"PATH": "/usr/bin:/bin"},
                       stdin=subprocess.DEVNULL)
    return r.stdout.strip(), r.stderr.strip()


@pytest.fixture
def jaula(tmp_path, web):
    if not (shutil.which("bwrap") and os.path.exists(BASE_PY)):
        pytest.skip("sin bwrap o sin /usr/bin/python3")
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "probe.py").write_text(PROBE)
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    (fuera / "secreto.txt").write_text("SECRETO-SINTETICO")
    (ws / "enlace").symlink_to(fuera / "secreto.txt")
    px = _proxy(web, component="sbx").start()
    try:
        so, se = _run(ws, "env", "PATH", sock=px.sock_path)
    except (OSError, subprocess.SubprocessError):
        so = ""
    if not so.startswith("ENV:"):
        px.stop()
        pytest.skip(f"bwrap no arranca aquí: {se[:120]}")
    yield ws, fuera, px, web
    px.stop()


def test_dentro_secreto_enlace_y_escritura_fallan(jaula):
    ws, fuera, px, _ = jaula
    assert _run(ws, "read", str(fuera / "secreto.txt"), sock=px.sock_path)[0] == "FALLO:FileNotFoundError"   # secreto sintético
    assert _run(ws, "read", str(ws / "enlace"), sock=px.sock_path)[0] == "FALLO:FileNotFoundError"          # enlace simbólico hacia fuera
    assert _run(ws, "write", "/usr/escape.txt", sock=px.sock_path)[0].startswith("FALLO:")                  # fuera del workspace
    assert _run(ws, "write", str(fuera / "x.txt"), sock=px.sock_path)[0].startswith("FALLO:")
    assert not (fuera / "x.txt").exists()
    assert _run(ws, "write", str(ws / "dentro.txt"), sock=px.sock_path)[0] == "ESCRITO"                     # control: sí dentro


def test_dentro_sin_red_directa_ni_dns(jaula):
    ws, _, px, web_port = jaula
    assert _run(ws, "resolve", "example.org", sock=px.sock_path)[0].startswith("FALLO:")                    # dominio no permitido
    assert _run(ws, "resolve", "allowed.test", sock=px.sock_path)[0].startswith("FALLO:")                   # ni el permitido: el DNS lo hace el proxy
    assert _run(ws, "socket", "127.0.0.1", str(web_port), sock=px.sock_path)[0].startswith("FALLO:")        # socket directo al anfitrión
    assert _run(ws, "socket", "1.1.1.1", "443", sock=px.sock_path)[0].startswith("FALLO:")
    assert _run(ws, "subproc", "127.0.0.1", str(web_port), sock=px.sock_path)[0].startswith("FALLO:")       # subproceso: mismas reglas
    assert px.decisions() == []                                                                              # nada llegó al proxy


def test_dentro_dominio_permitido_por_proxy_y_trazado(jaula):
    ws, _, px, web_port = jaula
    assert _run(ws, "http", f"http://allowed.test:{web_port}/x?k=SECRETO", sock=px.sock_path)[0] == "HTTP:hola-desde-allowed"
    assert _run(ws, "http", f"http://prohibido.test:{web_port}/", sock=px.sock_path)[0] == "HTTP403"
    rs = _wait(px, 2)
    assert [(r["host"], r["decision"]) for r in rs] == [("allowed.test", "allow"), ("prohibido.test", "deny")]
    assert "SECRETO" not in json.dumps(rs)
    # sin el proxy montado, el mismo comando no sale a ninguna parte
    assert _run(ws, "http", f"http://allowed.test:{web_port}/", sock=None)[0].startswith("FALLO:")
