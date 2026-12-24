"""P51 · el entorno de los subprocesos no lleva secretos del padre; lo marcado deny no pasa nunca; S5 sin sudo."""
import inspect
import json
import os

from app.core import envutil

PADRE = {"PATH": "/usr/bin", "HOME": "/h", "LANG": "es_ES.UTF-8", "OPENAI_API_KEY": "sk-x", "GITHUB_TOKEN": "ghp_x",
         "AWS_SECRET_ACCESS_KEY": "a", "ANDROMEDA_SESSION_TOKEN": "t", "HTTPS_PROXY": "http://p"}


def test_entorno_minimo_sin_secretos():
    env = envutil.build_child_env("x", source=PADRE)
    assert env == {"PATH": "/usr/bin", "HOME": "/h", "LANG": "es_ES.UTF-8", **({"PYTHONUTF8": "1"} if os.name == "nt" else {})}
    assert envutil.build_child_env("x", network=True, source=PADRE)["HTTPS_PROXY"] == "http://p"
    assert envutil.build_child_env("x", allow=("GITHUB_TOKEN",), source=PADRE)["GITHUB_TOKEN"] == "ghp_x"


def test_deny_gana_incluso_si_se_pide(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    (tmp_path / "security.json").write_text(json.dumps({"credentials": {"env_vars": [{"name": "GITHUB_TOKEN", "mode": "deny"}]}}),
                                            encoding="utf-8")
    assert "GITHUB_TOKEN" not in envutil.build_child_env("x", allow=("GITHUB_TOKEN",), source=PADRE)
    from app.mcp.protocol import build_child_env as mcp_env
    assert "GITHUB_TOKEN" not in mcp_env({"GITHUB_TOKEN": "x"}, source=PADRE)


def test_doctor_lista_nombres_sensibles_sin_valores():
    nombres = envutil.sensitive_in_environment(PADRE)
    assert "OPENAI_API_KEY" in nombres and "GITHUB_TOKEN" in nombres and "sk-x" not in " ".join(nombres)


def test_ningun_subproceso_hereda_os_environ_completo():
    from app.core import doc_reader, lang_install
    from app.media import image_gen, tts_neural, voice
    from app.routes import sandbox
    for m in (sandbox, tts_neural, voice, doc_reader, image_gen, lang_install):
        src = inspect.getsource(m)
        assert "**os.environ" not in src and "dict(os.environ)" not in src, m.__name__
        assert "build_child_env" in src, m.__name__


def test_s5_sin_sudo():
    from app.routes import sandbox
    assert '"sudo", "apt-get"' not in inspect.getsource(sandbox)


# ── HF121-09: ningún subproceso nuevo hereda el entorno entero ──
# Binarios del propio sistema que solo consultan o cierran un proceso (sin red ni código de terceros). Solo puede ENCOGER.
SIN_ENV = {"core/platform/wsl.py": 1, "core/processes.py": 2, "diagnostics/selftest.py": 3, "diagnostics/selftest_memoria.py": 1,
           "diagnostics/selftest_seguridad.py": 1, "execution/code_pty.py": 1, "execution/commands.py": 1, "execution/isolation.py": 1,
           "execution/sandbox.py": 1, "execution/winsandbox.py": 2}


def test_ningun_subproceso_nuevo_hereda_el_entorno_completo():
    import ast
    from collections import Counter
    from pathlib import Path
    app = Path(__file__).resolve().parents[1] / "backend" / "app"
    vistos = Counter()
    for f in app.rglob("*.py"):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if not isinstance(n, ast.Call):
                continue
            nombre, base = getattr(n.func, "attr", ""), getattr(getattr(n.func, "value", None), "id", "")
            lanza = nombre in ("create_subprocess_exec", "create_subprocess_shell") or (
                base == "subprocess" and nombre in ("run", "Popen", "check_output", "check_call", "call"))
            claves = {k.arg for k in n.keywords}
            if lanza and "env" not in claves and None not in claves:
                vistos[f.relative_to(app).as_posix()] += 1
    assert dict(vistos) == SIN_ENV, "pasa env=build_child_env(...)"


def test_abrir_con_no_entrega_secretos_y_conserva_la_sesion_grafica(monkeypatch):
    from app.platform_support.env import DESKTOP, build_child_env
    monkeypatch.setenv("ANDROMEDA_SESSION_TOKEN", "secreto")
    monkeypatch.setenv("OPENAI_API_KEY", "secreto")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    env = build_child_env("abrir-con", DESKTOP)
    assert env["WAYLAND_DISPLAY"] == "wayland-0" and "secreto" not in env.values()


def test_comprobar_js_no_deja_el_guion_en_disco_si_node_se_cuelga(monkeypatch, tmp_path):
    import subprocess
    import tempfile
    from app.execution import lint
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr("shutil.which", lambda n: "/usr/bin/node")

    def colgado(*a, **k):
        assert "ANDROMEDA_SESSION_TOKEN" not in k["env"]
        raise subprocess.TimeoutExpired(a[0], 8)
    monkeypatch.setattr(subprocess, "run", colgado)
    assert lint.js_problemas("let a = 1;") == []
    assert list(tmp_path.iterdir()) == []
