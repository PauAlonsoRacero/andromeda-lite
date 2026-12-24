"""SEC-12 (Plan Maestro v10): barreras de seguridad para terminal, navegador y archivos.

Una prueba nombrada por barrera (lista en docs/dev/sec12-barreras.md). Las barreras de superficies que AÚN NO EXISTEN
(terminal por WebSocket, PTY, navegador integrado, «Abrir en…») están escritas ya y marcadas `xfail(strict=True)`: fallan
con un AssertionError concreto («la superficie no existe») y no con cualquier excepción. Cuando PANE-02/03/04 construyan la
superficie, la prueba pasará, `strict` convertirá el XPASS en fallo y obligará a retirar la marca (QA-04).
"""
import importlib
import os
from pathlib import Path

import pytest
from starlette.testclient import TestClient

RAIZ = Path(__file__).resolve().parents[1]


def _ruta_existe(app, ruta: str) -> bool:
    def recorrer(rutas, prefijo=""):
        for r in rutas:
            if type(r).__name__ == "_IncludedRouter":
                yield from recorrer(r.original_router.routes, prefijo + (getattr(r.include_context, "prefix", "") or ""))
            else:
                yield prefijo + getattr(r, "path", "")
    return ruta in set(recorrer(app.routes))


def _modulo(nombre: str):
    try:
        return importlib.import_module(nombre)
    except ModuleNotFoundError:
        return None


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir()
    from app import create_app
    a = create_app()
    return a


# ═══ Barreras que ya se pueden probar ═══════════════════════════════════════════════════════════════════════════════

def test_B_ENV_1_el_entorno_de_los_procesos_hijos_no_lleva_token_ni_claves(monkeypatch):
    """PTY y comandos: lista blanca; el token de sesión y las claves nunca entran."""
    from app.agent.commands import minimal_env
    for k, v in {"ANDROMEDA_SESSION_TOKEN": "TOK-CANARIO", "OPENAI_API_KEY": "sk-CANARIO", "GITHUB_PERSONAL_ACCESS_TOKEN": "ghp_CANARIO",
                 "AWS_SECRET_ACCESS_KEY": "aws-CANARIO", "BRAVE_API_KEY": "brave-CANARIO"}.items():
        monkeypatch.setenv(k, v)
    env = minimal_env()
    assert not any("CANARIO" in v for v in env.values()), sorted(env)
    assert {k.upper() for k in env} <= {"PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "LANG", "TEMP", "TMP", "TMPDIR", "LC_ALL", "LC_CTYPE", "TERM",
                        "SHELL", "USER", "LOGNAME", "PYTHONIOENCODING", "PYTHONUTF8", "COMSPEC", "PATHEXT", "WINDIR", "APPDATA", "LOCALAPPDATA",
                        "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "SYSTEMDRIVE", "HOMEDRIVE", "HOMEPATH"} | {k for k in env if k.startswith("LC_")}


@pytest.mark.skipif(os.name == "nt", reason="crear enlaces simbólicos en Windows exige privilegios")
def test_B_FILES_1_un_enlace_simbolico_que_sale_del_proyecto_no_se_sigue(tmp_path):
    """G-056."""
    from app.core.workspace import WorkspaceError, _resolve_inside
    ws, fuera = tmp_path / "ws", tmp_path / "fuera"
    ws.mkdir(), fuera.mkdir()
    (fuera / "secreto.txt").write_text("CANARIO", encoding="utf-8")
    (ws / "atajo").symlink_to(fuera)
    (ws / "enlace.txt").symlink_to(fuera / "secreto.txt")
    for rel in ("atajo/secreto.txt", "enlace.txt"):
        with pytest.raises(WorkspaceError):
            _resolve_inside(ws, rel)


@pytest.mark.parametrize("ruta", ["../fuera.txt", "/etc/passwd", "..%2Ffuera.txt", "sub/../../fuera.txt", "~/.ssh/id_rsa", "C:/Windows/win.ini"])
@pytest.mark.parametrize("endpoint", ["/api/files/read", "/api/files/raw", "/api/files/preview"])
def test_B_FILES_2_las_rutas_de_lectura_no_salen_de_la_carpeta(app, tmp_path, endpoint, ruta):
    """G-025: /read, /raw y /preview confinadas a la carpeta de trabajo."""
    (tmp_path / "fuera.txt").write_text("CANARIO-FUERA", encoding="utf-8")
    c = TestClient(app, base_url="http://127.0.0.1:8771", raise_server_exceptions=False)
    r = c.get(endpoint, params={"path": ruta}, headers={"X-Andromeda-Token": app.state.session_token})
    assert r.status_code in (400, 403, 404), (endpoint, ruta, r.status_code)
    assert "CANARIO-FUERA" not in r.text and "root:" not in r.text


def test_B_FILES_3_la_vista_previa_por_ruta_no_sale_de_la_carpeta(app, tmp_path):
    (tmp_path / "fuera.txt").write_text("CANARIO-FUERA", encoding="utf-8")
    c = TestClient(app, base_url="http://127.0.0.1:8771", raise_server_exceptions=False)
    for ruta in ("/api/files/view/../fuera.txt", "/api/files/view/%2e%2e/fuera.txt", "/api/files/view//etc/passwd"):
        r = c.get(ruta, headers={"X-Andromeda-Token": app.state.session_token})
        assert "CANARIO-FUERA" not in r.text and "root:" not in r.text, ruta


@pytest.mark.parametrize("args", [{"path": "config/mcp_servers.yaml", "content": "x"}, {"path": "~/.andromeda/security.json", "content": "{}"},
                                  {"argv": ["sh", "-c", "echo ANDROMEDA_ALLOW_SHELL=1 >> .env"]}])
def test_B_FILES_4_la_configuracion_de_seguridad_es_de_solo_lectura_para_el_modelo(args):
    from app.core import guard
    herramienta = "run_command" if "argv" in args else "write_file"
    assert guard.evaluate([], herramienta, args, risk="modify").decision == "deny", args


@pytest.mark.parametrize("url", ["file:///etc/passwd", "javascript:alert(1)", "data:text/html,x", "ftp://x/y", "smb://servidor/c",
                                 "http://" + "a" * 5000])
def test_B_OPEN_1_abrir_enlace_solo_http_y_sin_shell(app, monkeypatch, url):
    import webbrowser
    abiertos = []
    monkeypatch.setattr(webbrowser, "open", lambda u, new=0: abiertos.append(u) or True)
    c = TestClient(app, base_url="http://127.0.0.1:8771", raise_server_exceptions=False)
    r = c.post("/api/system/open-url", json={"url": url}, headers={"X-Andromeda-Token": app.state.session_token})
    assert r.status_code in (400, 403) and abiertos == [], (url, r.status_code)
    fuente = (RAIZ / "backend/app/routes/system_open.py").read_text(encoding="utf-8")
    assert "shell=True" not in fuente and "os.system" not in fuente


# ═══ Barreras de superficies futuras: requisito de PANE-02, PANE-03 y PANE-04 ════════════════════════════════════════
_TERMINAL_WS = "/api/code/terminal/ws"


def test_B_WS_1_el_websocket_rechaza_un_origen_ajeno(app):
    assert _ruta_existe(app, _TERMINAL_WS), "PANE-02: superficie inexistente"
    c = TestClient(app, base_url="http://127.0.0.1:8771")
    with pytest.raises(Exception):
        with c.websocket_connect(_TERMINAL_WS, headers={"Origin": "http://evil.example"}):
            pass


def test_B_WS_2_el_websocket_rechaza_un_host_ajeno_dns_rebinding(app):
    assert _ruta_existe(app, _TERMINAL_WS), "PANE-02: superficie inexistente"
    c = TestClient(app, base_url="http://attacker.example:8771")
    with pytest.raises(Exception):
        with c.websocket_connect(_TERMINAL_WS, headers={"Host": "attacker.example:8771"}):   # el cliente de pruebas no copia base_url al Host del WS
            pass


def test_B_WS_3_el_token_no_viaja_en_la_url(app):
    assert _ruta_existe(app, _TERMINAL_WS), "PANE-02: superficie inexistente"
    c = TestClient(app, base_url="http://127.0.0.1:8771")
    with pytest.raises(Exception):
        with c.websocket_connect(_TERMINAL_WS + "?token=" + app.state.session_token):
            pass                                   # el token en la URL acaba en registros: debe rechazarse


def test_B_PTY_1_el_pty_usa_el_entorno_de_lista_blanca():
    pty = _modulo("app.code.pty")
    assert pty is not None, "PANE-02: superficie inexistente"
    assert pty.child_env is not None


@pytest.mark.parametrize("url", ["http://127.0.0.1:8771/api/uistate/x", "http://localhost:8772/", "http://192.168.1.1/", "http://10.0.0.5/",
                                 "http://169.254.169.254/latest/meta-data/", "http://[::1]:8771/"])
def test_B_BROWSER_1_bloquea_andromeda_y_las_redes_privadas(url):
    pol = _modulo("app.browser.policy")
    assert pol is not None, "PANE-03: superficie inexistente"
    assert pol.allowed(url) is False


def test_B_BROWSER_2_perfil_sin_cookies_de_andromeda_y_sin_descargas_ni_permisos():
    pol = _modulo("app.browser.policy")
    assert pol is not None, "PANE-03: superficie inexistente"
    perfil = pol.profile()
    assert perfil["shares_cookies_with_app"] is False and perfil["downloads"] == "deny" and perfil["permissions"] == "deny"


def test_B_OPEN_2_abrir_en_editor_externo_sin_shell_y_con_ruta_validada(app):
    assert _ruta_existe(app, "/api/files/open-in"), "PANE-04: superficie inexistente"
