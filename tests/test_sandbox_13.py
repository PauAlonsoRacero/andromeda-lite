"""Aislamiento del SO para run_command (1.3). Linux se ejecuta de verdad; macOS y Windows solo se comprueban en texto/estructuras."""
import asyncio
import ctypes
import os
import shutil
import socket
import sys
import threading

import pytest

from app.agent import sandbox
from app.agent.commands import disclaimer, run_argv
from app.agent.tools import ToolError

LINUX = sys.platform.startswith("linux")
BWRAP = sandbox._detect_platform().kind == "bwrap" if LINUX else False
needs_bwrap = pytest.mark.skipif(not BWRAP, reason="bubblewrap no disponible aquí")
needs_unshare = pytest.mark.skipif(not (LINUX and shutil.which("unshare")), reason="sin unshare")


@pytest.fixture(autouse=True)
def _limpio(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_SANDBOX", raising=False)
    monkeypatch.delenv("ANDROMEDA_SANDBOX_NET", raising=False)
    sandbox._reset_cache()
    yield
    sandbox._reset_cache()


def run(argv, cwd):
    return asyncio.run(run_argv(argv, cwd, timeout=20))


@pytest.fixture
def puerto():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(5)
    n = {"c": 0}

    def acepta():
        while True:
            try:
                c, _ = s.accept(); n["c"] += 1; c.close()
            except OSError:
                return
    threading.Thread(target=acepta, daemon=True).start()
    yield s.getsockname()[1], n
    s.close()


@needs_bwrap
def test_bwrap_escribe_en_el_proyecto(tmp_path):
    code, out, _ = run(["bash", "-c", "echo hola > f.txt; pwd"], tmp_path)
    assert code == 0 and (tmp_path / "f.txt").read_text() == "hola\n" and str(tmp_path) in out


@needs_bwrap
def test_bwrap_no_escribe_fuera(tmp_path):
    proyecto, hermano = tmp_path / "p", tmp_path / "otro"
    proyecto.mkdir(); hermano.mkdir()
    code, out, _ = run(["bash", "-c", f"echo x > {hermano}/pwn.txt; echo x > /usr/pwn 2>&1; echo x > /etc/pwn 2>&1"], proyecto)
    assert not (hermano / "pwn.txt").exists() and not os.path.exists("/usr/pwn") and not os.path.exists("/etc/pwn")
    assert "Read-only" in out or "No such file" in out or "denied" in out


@needs_bwrap
def test_bwrap_no_ve_la_carpeta_personal(tmp_path, monkeypatch):
    home = tmp_path / "home"; (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_rsa").write_text("SECRETO")
    proyecto = tmp_path / "proj"; proyecto.mkdir()
    monkeypatch.setenv("HOME", str(home))
    code, out, _ = run(["bash", "-c", f"cat {home}/.ssh/id_rsa; echo $HOME"], proyecto)
    assert "SECRETO" not in out and out.strip().endswith("/tmp")


@needs_bwrap
def test_bwrap_sin_red_por_defecto_y_con_red_si_se_pide(tmp_path, puerto, monkeypatch):
    p, n = puerto
    cmd = ["bash", "-c", f"echo > /dev/tcp/127.0.0.1/{p} && echo CONECTO || echo SIN_RED"]
    _, out, _ = run(cmd, tmp_path)
    assert "SIN_RED" in out and n["c"] == 0
    monkeypatch.setenv("ANDROMEDA_SANDBOX_NET", "1")
    _, out, _ = run(cmd, tmp_path)
    assert "CONECTO" in out                     # --share-net: ahora llega al servidor local


@needs_bwrap
def test_bwrap_mata_a_los_descendientes_al_expirar(tmp_path):
    code, out, to = asyncio.run(run_argv(["bash", "-c", "sleep 30"], tmp_path, timeout=1))
    assert to is True and code is None


@needs_bwrap
def test_bwrap_comando_inexistente_da_error_claro(tmp_path):
    with pytest.raises(ToolError, match="no-existe-xyz"):
        run(["no-existe-xyz"], tmp_path)


@needs_unshare
def test_unshare_bloquea_la_red(tmp_path, puerto):
    p, n = puerto
    info = sandbox.SandboxInfo("unshare", True, "unrestricted", True, "unrestricted", "x")
    argv = sandbox.wrap_argv(["bash", "-c", f"echo > /dev/tcp/127.0.0.1/{p} && echo CONECTO || echo SIN_RED"], tmp_path, info)
    import subprocess
    r = subprocess.run(argv, capture_output=True, text=True, timeout=20, cwd=tmp_path)
    if "unshare" in r.stderr and "failed" in r.stderr:
        pytest.skip("unshare sin permisos aquí")
    assert "SIN_RED" in r.stdout and n["c"] == 0


def test_politica_off_no_envuelve(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "off")
    info = sandbox.detect()
    assert info.kind == "off" and sandbox.wrap_argv(["ls"], tmp_path, info) == ["ls"]
    assert "desactivado" in disclaimer()


def test_politica_required_sin_aislamiento_no_ejecuta(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "required")
    monkeypatch.setattr(sandbox, "_detect_platform", lambda: sandbox.NONE)
    with pytest.raises(ToolError, match="required"):
        run(["echo", "hola"], tmp_path)


def test_politica_required_en_windows_no_basta_el_job(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "required")
    job = sandbox.SandboxInfo("jobobject", True, "unrestricted", False, "unrestricted", "x")
    assert sandbox.blocked_by_policy(job)               # el Job no aísla archivos ni red: no cuenta como «required»


def test_sin_aislamiento_falla_cerrado_por_defecto(tmp_path, monkeypatch):
    # AND-05: antes («funciona como antes») el modo auto caía al anfitrión. Ahora, sin mecanismo, NO se ejecuta nada.
    monkeypatch.setattr(sandbox, "_detect_platform", lambda: sandbox.NONE)
    marca = tmp_path / "ejecutado"
    with pytest.raises(ToolError, match="ANDROMEDA_SANDBOX=off"):
        run(["touch", str(marca)], tmp_path)
    assert not marca.exists()                           # el proceso ni siquiera se lanzó
    assert "Sin aislamiento" in disclaimer()


def test_sin_aislamiento_opt_in_explicito_ejecuta_y_avisa(tmp_path, monkeypatch, caplog):
    import logging
    monkeypatch.setattr(sandbox, "_detect_platform", lambda: sandbox.NONE)
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "off")
    monkeypatch.setattr(sandbox, "_OFF_WARNED", False)
    with caplog.at_level(logging.WARNING, logger=sandbox.__name__):
        code, out, _ = run(["echo", "hola"], tmp_path)
    assert code == 0 and "hola" in out
    assert any("ANDROMEDA_SANDBOX=off" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("kind", ["seatbelt", "appcontainer", "bwrap"])
def test_auto_con_mecanismo_real_no_se_bloquea(kind):
    # no rompe macOS/Windows/Linux: los mecanismos con aislamiento de archivos siguen pasando en auto
    assert sandbox.blocked_by_policy(sandbox.SandboxInfo(kind, True, "project", True, "most", "x")) is None


@pytest.mark.parametrize("kind", ["unshare", "jobobject"])
def test_auto_con_aislamiento_parcial_bloquea_salvo_opt_in(kind, monkeypatch):
    """Auditoría 3-dic #7 (cambio de contrato, más estricto): unshare/Job no restringen archivos → en `auto` fallan cerrado."""
    monkeypatch.delenv("ANDROMEDA_SANDBOX_ALLOW_PARTIAL", raising=False)
    info = sandbox.SandboxInfo(kind, True, "unrestricted", True, "unrestricted", "x")
    assert sandbox.blocked_by_policy(info)
    monkeypatch.setenv("ANDROMEDA_SANDBOX_ALLOW_PARTIAL", "1")
    assert sandbox.blocked_by_policy(info) is None


def test_auto_sin_mecanismo_bloquea_con_mensaje_traducible():
    why = sandbox.blocked_by_policy(sandbox.NONE)
    assert why and "no se ha ejecutado nada" in why       # mismo sentido que la clave i18n err.sandbox_blocked


def test_segundo_plano_tambien_falla_cerrado(tmp_path, monkeypatch):
    from app.agent import background
    monkeypatch.setattr(sandbox, "_detect_platform", lambda: sandbox.NONE)
    with pytest.raises(ToolError):
        background._start(["echo", "x"], tmp_path, command="echo x", session="s", port=None)


def test_texto_honesto_segun_mecanismo(monkeypatch):
    monkeypatch.setattr(sandbox, "_detect_platform", lambda: sandbox.SandboxInfo("unshare", True, "unrestricted", True, "unrestricted", "Solo red bloqueada (unshare)."))
    assert "Solo red bloqueada" in disclaimer() and "aislado" not in disclaimer().lower()


# ── macOS (solo texto: no se ha ejecutado en macOS) ─────────────────────────
def test_perfil_seatbelt(tmp_path):
    prof = sandbox.seatbelt_profile(tmp_path, home="/Users/pau")
    assert prof.startswith("(version 1)\n(allow default)\n(deny file-write*)")
    assert f'(subpath "{tmp_path.resolve()}")' in prof and "(deny network*)" in prof
    assert '(deny file-read* file-write* (subpath "/Users/pau/.ssh"))' in prof and "/Users/pau/Library/Keychains" in prof
    assert "(deny network*)" not in sandbox.seatbelt_profile(tmp_path, home="/Users/pau", network=True)


def test_perfil_seatbelt_escapa_comillas_y_rechaza_control(tmp_path):
    raro = tmp_path / 'a"b)(allow file-write* (subpath "x"))'
    raro.mkdir()
    prof = sandbox.seatbelt_profile(raro, home="/h")
    assert '\\"' in prof and '(subpath "x"))' not in prof.replace('\\"', "")        # la comilla no cierra la cadena
    with pytest.raises(ValueError):
        sandbox.seatbelt_profile(tmp_path, home="/h\nx")


def test_wrap_seatbelt_prefijo(tmp_path):
    info = sandbox.SandboxInfo("seatbelt", True, "project", True, "most", "x")
    argv = sandbox.wrap_argv(["ls", "-l"], tmp_path, info)
    assert argv[:2] == ["/usr/bin/sandbox-exec", "-p"] and argv[3:] == ["ls", "-l"]


# ── Windows (solo estructuras: no se ha ejecutado en Windows) ───────────────
def test_estructuras_del_job_object():
    _, EXT, UI = sandbox._job_structs()
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        assert ctypes.sizeof(EXT) == 144 and ctypes.sizeof(sandbox._job_structs()[0]) == 64     # tamaños documentados de la API
    assert ctypes.sizeof(UI) == 4
    assert sandbox.job_limit_flags() == 0x8 | 0x100 | 0x2000 | 0x400


@pytest.mark.skipif(os.name == "nt", reason="solo fuera de Windows")
def test_job_fuera_de_windows_no_hace_nada():
    assert sandbox.apply_job(os.getpid()) is None
    sandbox.close_job(None)


def test_ruta_del_estado(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    with _client(tmp_path, monkeypatch) as c:
        j = c.get("/api/agent/sandbox").json()
        assert j["kind"] == sandbox.detect().kind and "detail" in j and j["network_allowed"] is False
