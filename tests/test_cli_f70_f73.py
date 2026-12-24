"""F70–F73 + token del CLI (C36) — el CLI no se cuelga, envía lo que dice y no ejecuta sin permiso."""
import importlib.util
import json
import os
import stat
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "cli" / "andromeda_cli.py"


def _cargar():
    spec = importlib.util.spec_from_file_location("andromeda_cli_t", CLI)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture
def cli():
    return _cargar()


def _parse(cli, *argv):
    return cli.build_parser().parse_args(list(argv))


# ── F70 ──────────────────────────────────────────────────────────────────────
def test_f70_tuberia_abierta_no_cuelga_el_cli():
    """`sleep 30 | andromeda "hola"`: leer stdin no puede esperar EOF eternamente."""
    codigo = (f"import importlib.util,sys;"
              f"s=importlib.util.spec_from_file_location('c',{str(CLI)!r});"
              f"m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
              f"print(repr(m.read_piped_stdin()))")
    p = subprocess.Popen([sys.executable, "-c", codigo], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True)   # stdin queda abierto
    try:
        out, _ = p.communicate(timeout=8)
    finally:
        p.kill()
    assert out.strip() == "''"


def test_f70_stdin_con_datos_se_lee_completo():
    codigo = (f"import importlib.util;"
              f"s=importlib.util.spec_from_file_location('c',{str(CLI)!r});"
              f"m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
              f"print(m.read_piped_stdin())")
    r = subprocess.run([sys.executable, "-c", codigo], input="línea 1\nlínea 2\n",
                       capture_output=True, text=True, timeout=10)
    assert "línea 1" in r.stdout and "línea 2" in r.stdout


# ── F71 ──────────────────────────────────────────────────────────────────────
def test_f71_model_llega_en_el_cuerpo(cli):
    a = _parse(cli, "hola", "--model", "qwen3:8b")
    assert cli.build_payload(a, "hola")["force_model"] == "qwen3:8b"


def test_f71_sin_model_no_se_envia_force_model(cli):
    a = _parse(cli, "hola")
    assert "force_model" not in cli.build_payload(a, "hola")


def test_f71_payload_no_lleva_conceptos_de_pro(cli):
    p = cli.build_payload(_parse(cli, "hola"), "hola")
    assert "specialists" not in p and "strategy" not in p


@pytest.mark.parametrize("flag", ["--specialist", "--strategy"])
def test_f71_opciones_de_pro_ya_no_existen(cli, flag):
    with pytest.raises(SystemExit):
        _parse(cli, "hola", flag, "x")


def test_f71_la_ayuda_no_promete_export():
    import re
    src = CLI.read_text(encoding="utf-8")
    assert not re.search(r"(?<![\w/])/export\b", src)        # como orden del REPL; «/api/incidents/export» es una ruta HTTP


def test_f71_el_historial_del_repl_se_envia(cli):
    hist = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]
    a = _parse(cli, "hola")
    p = cli.build_payload(a, "c", history=hist)
    assert p["conversation_history"] == hist


def test_f71_version_coincide_con_VERSION(cli):
    assert cli.VERSION == (ROOT / "VERSION").read_text().strip()


def test_f71_sync_version_actualiza_el_cli():
    assert "andromeda_cli.py" in (ROOT / "scripts" / "sync_version.py").read_text()


# ── F72 ──────────────────────────────────────────────────────────────────────
def test_f72_no_color_y_term_dumb(cli, monkeypatch):
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm")
    assert cli._supports_color() is True
    monkeypatch.setenv("NO_COLOR", "1")
    assert cli._supports_color() is False
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setenv("TERM", "dumb")
    assert cli._supports_color() is False


def test_f72_color_en_windows_con_terminal(cli, monkeypatch):
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.setattr(cli.os, "name", "nt")
    assert cli._supports_color() is True


def test_f72_cp1252_no_revienta_al_imprimir_el_logo():
    codigo = (f"import importlib.util;"
              f"s=importlib.util.spec_from_file_location('c',{str(CLI)!r});"
              f"m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
              f"m.setup_stdio();print(m.ANDROMEDA_LOGO)")
    env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
    r = subprocess.run([sys.executable, "-c", codigo], capture_output=True,
                       env=env, timeout=10)
    assert r.returncode == 0, r.stderr.decode(errors="replace")


# ── F73 ──────────────────────────────────────────────────────────────────────
CODIGO = "open(__import__('sys').argv[0] + '.marca', 'w').write('ejecutado')"


def test_f73_sin_confirmacion_no_se_ejecuta(cli, tmp_path, monkeypatch):
    marca = tmp_path / "ejecutado.txt"
    code = f"open({str(marca)!r}, 'w').write('x')"
    assert cli.run_generated_code(code, ask=lambda _: "n") is False
    assert not marca.exists()


def test_f73_sin_terminal_no_se_ejecuta_nunca(cli, tmp_path):
    marca = tmp_path / "ejecutado.txt"
    code = f"open({str(marca)!r}, 'w').write('x')"
    assert cli.run_generated_code(code, ask=None) is False
    assert not marca.exists()


def test_f73_con_confirmacion_explicita_se_ejecuta_y_se_muestra_el_codigo(cli, tmp_path, capsys):
    marca = tmp_path / "ejecutado.txt"
    code = f"open({str(marca)!r}, 'w').write('x')"
    assert cli.run_generated_code(code, ask=lambda _: "s") is True
    assert marca.read_text() == "x"
    assert "open(" in capsys.readouterr().out          # vista previa del código


def test_f73_respuesta_ambigua_cuenta_como_no(cli, tmp_path):
    marca = tmp_path / "e.txt"
    code = f"open({str(marca)!r}, 'w').write('x')"
    for resp in ("", "quizá", "yes please maybe"):
        assert cli.run_generated_code(code, ask=lambda _, r=resp: r) is False
    assert not marca.exists()


# ── token del CLI (C36) y URL ────────────────────────────────────────────────
class _Registro(BaseHTTPRequestHandler):
    visto = []

    def _resp(self):
        _Registro.visto.append((self.command, self.path, dict(self.headers)))
        cuerpo = b'{"status":"ok"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        self._resp()

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self._resp()

    def log_message(self, *a):
        pass


@pytest.fixture
def servidor():
    _Registro.visto = []
    srv = HTTPServer(("127.0.0.1", 0), _Registro)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_token_se_envia_en_get_y_post(cli, servidor, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_TOKEN", "tok-123")
    cli._get(servidor + "/api/health")
    cli._post(servidor + "/api/x", {"a": 1})
    cabeceras = [{k.lower(): v for k, v in h.items()} for _, _, h in _Registro.visto]
    assert all(h.get("x-andromeda-token") == "tok-123" for h in cabeceras)


def test_token_se_lee_del_archivo_de_sesion(cli, tmp_path, monkeypatch):
    monkeypatch.delenv("ANDROMEDA_TOKEN", raising=False)
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    (tmp_path / "session.json").write_text(json.dumps({"url": "http://127.0.0.1:8772", "token": "del-archivo"}))
    assert cli.load_token() == "del-archivo"
    assert cli.default_url() == "http://127.0.0.1:8772"


def test_variable_de_entorno_gana_al_archivo(cli, tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    (tmp_path / "session.json").write_text(json.dumps({"token": "archivo"}))
    monkeypatch.setenv("ANDROMEDA_TOKEN", "entorno")
    assert cli.load_token() == "entorno"


def test_status_respeta_url(cli, servidor, monkeypatch, capsys):
    monkeypatch.setattr(cli.sys, "argv", ["andromeda", "status", "--url", servidor, "--json"])
    cli.main()
    assert any(p.startswith("/api/health") for _, p, _ in _Registro.visto)


def test_backend_escribe_session_json_solo_para_el_usuario(tmp_path):
    from app.cli_session import write_session_file
    ruta = write_session_file("secreto-xyz", 8772, data_dir=tmp_path)
    datos = json.loads(ruta.read_text())
    assert datos["token"] == "secreto-xyz" and datos["url"] == "http://127.0.0.1:8772"
    if os.name != "nt":
        assert stat.S_IMODE(ruta.stat().st_mode) == 0o600
