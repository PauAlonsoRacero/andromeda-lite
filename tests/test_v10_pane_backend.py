"""PANE-02/03/04 (backend): terminal PTY por WebSocket, política del navegador y «Abrir en…», con las barreras de SEC-12."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

WSH = {"Host": "127.0.0.1:8771", "Origin": "http://127.0.0.1:8771"}
pytestmark_posix = pytest.mark.skipif(os.name == "nt", reason="PTY real solo POSIX; el contrato de ConPTY se prueba con un falso en test_v10_pane_conpty.py")


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir()
    from app import create_app
    from app.code.pty import HUB
    app = create_app()
    # `with`: un único bucle de eventos para todas las peticiones (como el servidor real); sin él, la tarea que lee el PTY
    # moriría al terminar la petición que crea el terminal.
    with TestClient(app, base_url="http://127.0.0.1:8771", raise_server_exceptions=False) as c:
        c.headers.update({"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"})
        c.app_state = app.state
        c.app_obj = app
        yield c
    HUB.close_all()


def _folder(cli, tmp_path):
    d = tmp_path / "proy"
    d.mkdir(exist_ok=True)
    r = cli.post("/api/code/folders", json={"path": str(d)})
    assert r.status_code in (200, 201), r.text
    return r.json().get("id") or r.json()["folder"]["id"], d


def _hello(cli, tid, token=None):
    return json.dumps({"type": "auth", "token": token or cli.app_state.session_token, "id": tid})


def _leer(ws, hasta: bytes, segundos=8):
    buf, fin = b"", time.time() + segundos
    while time.time() < fin and hasta not in buf:
        m = ws.receive()
        if m.get("bytes"):
            buf += m["bytes"]
    return buf


@pytestmark_posix
def test_terminal_interactiva_eco_resize_y_recarga_conserva_contenido(cli, tmp_path):
    fid, _ = _folder(cli, tmp_path)
    t = cli.post("/api/code/terminals", json={"folder": fid, "isolated": False}).json()
    assert t["alive"] and t["mode"] == "normal"
    with cli.websocket_connect("/api/code/terminal/ws", headers=WSH) as ws:
        ws.send_text(_hello(cli, t["id"]))
        assert json.loads(ws.receive_text())["type"] == "ready"
        ws.send_text(json.dumps({"type": "input", "data": "echo ANDRO$((20+22))\n"}))
        assert b"ANDRO42" in _leer(ws, b"ANDRO42\r")
        ws.send_text(json.dumps({"type": "resize", "cols": 101, "rows": 33}))
        ws.send_text(json.dumps({"type": "input", "data": "stty size\n"}))
        assert b"33 101" in _leer(ws, b"33 101")
    # «recargar»: otra conexión al mismo terminal recibe lo escrito antes
    with cli.websocket_connect("/api/code/terminal/ws", headers=WSH) as ws:
        ws.send_text(_hello(cli, t["id"]))
        assert json.loads(ws.receive_text())["type"] == "ready"
        assert b"ANDRO42" in _leer(ws, b"ANDRO42")


@pytestmark_posix
def test_el_pty_no_recibe_token_ni_claves_y_el_cwd_es_la_carpeta(cli, tmp_path, monkeypatch):
    from app.code import pty
    monkeypatch.setenv("ANDROMEDA_SESSION_TOKEN", "TOK-CANARIO")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-CANARIO")
    env = pty.child_env()
    assert not any("CANARIO" in v for v in env.values()) and env["TERM"] == "xterm-256color"
    fid, d = _folder(cli, tmp_path)
    t = cli.post("/api/code/terminals", json={"folder": fid, "isolated": False}).json()
    assert Path(t["cwd"]).resolve() == d.resolve()


@pytestmark_posix
def test_websocket_sin_token_o_con_token_malo_se_cierra(cli, tmp_path):
    fid, _ = _folder(cli, tmp_path)
    t = cli.post("/api/code/terminals", json={"folder": fid, "isolated": False}).json()
    for hello in (_hello(cli, t["id"], token="falso"), json.dumps({"type": "input", "data": "x"}), "no-es-json"):
        with cli.websocket_connect("/api/code/terminal/ws", headers=WSH) as ws:
            ws.send_text(hello)
            with pytest.raises(WebSocketDisconnect) as e:
                ws.receive_text()
            assert e.value.code == 1008


@pytestmark_posix
def test_origen_ajeno_host_ajeno_y_token_en_url_se_rechazan_antes_de_aceptar(cli, tmp_path):
    for hdr in ({**WSH, "Origin": "http://evil.example"}, {"Host": "attacker.example:8771", "Origin": "http://attacker.example:8771"},
                {"Host": "attacker.example:8771"}):
        with pytest.raises(WebSocketDisconnect) as e:
            with cli.websocket_connect("/api/code/terminal/ws", headers=hdr):
                pass
        assert e.value.code == 1008, hdr
    with pytest.raises(WebSocketDisconnect) as e:                                  # el token en la URL se rechaza
        with cli.websocket_connect("/api/code/terminal/ws?token=" + cli.app_state.session_token, headers=WSH):
            pass
    assert e.value.code == 1008


@pytestmark_posix
def test_cerrar_mata_el_grupo_de_procesos_sin_huerfanos_y_pide_confirmacion(cli, tmp_path):
    fid, _ = _folder(cli, tmp_path)
    t = cli.post("/api/code/terminals", json={"folder": fid, "isolated": False}).json()
    from app.code.pty import HUB
    term = HUB.get(t["id"])
    with cli.websocket_connect("/api/code/terminal/ws", headers=WSH) as ws:
        ws.send_text(_hello(cli, t["id"]))
        ws.receive_text()
        ws.send_text(json.dumps({"type": "input", "data": "sleep 300 &\n"}))
        time.sleep(0.6)
    pid = term.backend.pid
    r = cli.delete(f"/api/code/terminals/{t['id']}")
    assert r.status_code == 409 and r.json()["needs_confirm"] is True      # hay un proceso en marcha
    assert cli.delete(f"/api/code/terminals/{t['id']}?force=true").status_code == 200
    time.sleep(0.3)
    hijos = subprocess.run(["pgrep", "-g", str(pid)], capture_output=True, text=True).stdout.split()
    assert not hijos, hijos
    assert HUB.get(t["id"]) is None


@pytestmark_posix
def test_tope_de_terminales_y_renombrar(cli, tmp_path, monkeypatch):
    from app.code import pty
    monkeypatch.setattr(pty, "MAX_TERMINALS", 2)
    fid, _ = _folder(cli, tmp_path)
    ids = [cli.post("/api/code/terminals", json={"folder": fid, "isolated": False}).json()["id"] for _ in range(2)]
    assert cli.post("/api/code/terminals", json={"folder": fid, "isolated": False}).status_code == 409
    assert cli.patch(f"/api/code/terminals/{ids[0]}", json={"title": "  build  "}).json()["title"] == "build"
    assert cli.patch(f"/api/code/terminals/{ids[0]}", json={"title": " "}).status_code == 400
    assert {x["id"] for x in cli.get(f"/api/code/terminals?folder={fid}").json()["terminals"]} == set(ids)


def test_carpeta_fuera_de_las_registradas_o_cwd_que_sale_se_rechaza(cli, tmp_path):
    assert cli.post("/api/code/terminals", json={"folder": "no-existe"}).status_code == 404
    fid, _ = _folder(cli, tmp_path)
    assert cli.post("/api/code/terminals", json={"folder": fid, "cwd": "../../etc"}).status_code == 400


def test_el_agente_no_puede_escribir_en_la_terminal_del_usuario():
    raiz = Path(__file__).resolve().parents[1] / "backend" / "app"
    for f in list((raiz / "agent").rglob("*.py")) + list((raiz / "mcp").rglob("*.py")):
        txt = f.read_text(encoding="utf-8")
        assert "code.pty" not in txt and "terminal/ws" not in txt, f


def test_windows_sin_pywinpty_lo_dice_en_vez_de_fallar(monkeypatch):
    from app.code import pty

    def _falta():
        raise ImportError("winpty")
    monkeypatch.setattr(pty, "_is_windows", lambda: True)
    monkeypatch.setattr(pty, "_load_winpty", _falta)
    with pytest.raises(pty.PtyUnavailable) as e:
        pty.Terminal("x", Path("."), "f")
    assert "Windows" in str(e.value) and e.value.reason == "winpty_missing"


# ── PANE-03: política del navegador ──────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("url", ["http://127.0.0.1:8771/api/x", "http://localhost:3000/", "http://192.168.0.7/", "http://[fd00::1]/",
                                 "http://169.254.169.254/", "http://metadata.google.internal/", "http://impresora.local/", "http://0.0.0.0/",
                                 "http://[::ffff:127.0.0.1]/", "file:///etc/passwd", "javascript:alert(1)", "http://u:p@example.org/",
                                 "http://100.64.0.1/", "http://127.1/"])
def test_politica_bloquea_privadas_locales_y_esquemas_peligrosos(url):
    from app.browser import policy
    assert policy.allowed(url) is False, url


def test_politica_bloquea_un_nombre_que_resuelve_a_una_ip_privada(monkeypatch):
    from app.browser import policy
    monkeypatch.setattr(policy.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("10.1.2.3", 80))])
    assert policy.reason("http://publico.example/") == "private_network"
    monkeypatch.setattr(policy.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 80))])
    assert policy.allowed("https://publico.example/") is True


def test_servidor_de_desarrollo_aprobado_si_pero_nunca_el_de_andromeda():
    from app.browser import policy
    try:
        assert policy.allowed("http://localhost:5173/") is False
        assert policy.approve_dev_server("localhost", 5173) and policy.allowed("http://localhost:5173/") is True
        assert policy.allowed("http://localhost:5174/") is False
        assert policy.approve_dev_server("localhost", 8771) is False and policy.reason("http://localhost:8771/") == "andromeda"
    finally:
        policy.revoke_dev_server("localhost", 5173)


def test_rutas_del_navegador_exigen_origen_y_token_y_aprueban_solo_local(cli):
    assert cli.post("/api/browser/check", json={"url": "http://10.0.0.1/"}).json() == {"allowed": False, "reason": "private_network"}
    assert cli.post("/api/browser/approve", json={"url": "http://example.org:3000/"}).status_code == 400
    assert cli.post("/api/browser/approve", json={"url": "http://localhost:8771/"}).status_code == 403
    assert cli.get("/api/browser/policy").json()["profile"]["downloads"] == "deny"
    assert cli.post("/api/browser/check", json={"url": "http://a.b/"}, headers={"Origin": "http://evil.example"}).status_code == 403
    assert cli.post("/api/browser/check", json={"url": "http://a.b/"}, headers={"X-Andromeda-Token": "falso"}).status_code in (401, 403)


# ── PANE-04: «Abrir en…» ─────────────────────────────────────────────────────────────────────────────────────────────
def test_abrir_en_valida_la_ruta_y_no_usa_shell(cli, tmp_path, monkeypatch):
    from app.routes import files
    (tmp_path / "ws" / "a.txt").write_text("x")
    lanzados = []
    monkeypatch.setattr(files.subprocess if hasattr(files, "subprocess") else subprocess, "Popen", lambda argv, **k: lanzados.append((argv, k)))
    monkeypatch.setattr("subprocess.Popen", lambda argv, **k: lanzados.append((argv, k)))
    monkeypatch.setattr("shutil.which", lambda n: "/usr/bin/" + n)
    for mala in ("../x", "/etc/passwd", "~/x", "C:/Windows"):
        assert cli.post("/api/files/open-in", json={"path": mala, "app": "default"}).status_code in (400, 404)   # «~» es un nombre más dentro de la carpeta
    assert not lanzados
    assert cli.post("/api/files/open-in", json={"path": "a.txt", "app": "rm -rf"}).status_code == 400
    assert cli.post("/api/files/open-in", json={"path": "no.txt", "app": "default"}).status_code == 404
    r = cli.post("/api/files/open-in", json={"path": "a.txt", "app": "vscode"})
    assert r.status_code == 200 and lanzados
    argv, kw = lanzados[0]
    assert isinstance(argv, list) and argv[-1].endswith("a.txt") and "shell" not in kw
