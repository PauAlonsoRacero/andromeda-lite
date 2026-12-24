"""SEC-01 (Plan Maestro v10, G-010/012/015/016): /api/sandbox/run pasa por el aislamiento del sistema operativo o lo dice.

BASE-01 lo reprodujo: el código se ejecutaba con el intérprete directamente, sin `wrap_argv`, y podía leer cualquier archivo
del usuario. Las pruebas «reales» necesitan bubblewrap (Linux) o Seatbelt (macOS) y se saltan donde no existen."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.agent import sandbox


def _info(kind):
    aislado = kind in ("bwrap", "seatbelt", "appcontainer")
    return sandbox.SandboxInfo(kind, kind != "none", "project" if aislado else "unrestricted", kind != "none",
                               "minimal" if aislado else "unrestricted", f"prueba {kind}")


@pytest.fixture
def espia(monkeypatch):
    """Sustituye la ejecución real: guarda el argv que se habría lanzado."""
    from app.routes import sandbox as rs
    visto = {}

    def _falso(cmd, **kw):
        visto["cmd"], visto["kw"] = list(cmd), kw
        return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(rs, "silent_run", _falso)
    return visto


@pytest.mark.asyncio
@pytest.mark.parametrize("malo", ["abc", -5, 0, 121, 99999, 1.5, True, None, [3]])
async def test_timeout_invalido_da_400(app_client, espia, malo):
    r = await app_client.post("/api/sandbox/run", json={"code": "print(1)", "language": "python", "timeout": malo})
    assert r.status_code == 400 and r.json()["error_key"] == "err.sandbox_timeout", r.text[:120]
    assert "cmd" not in espia


@pytest.mark.asyncio
async def test_codigo_enorme_y_lenguaje_no_texto_dan_400(app_client, espia):
    r = await app_client.post("/api/sandbox/run", json={"code": "x" * 300_000, "language": "python"})
    assert r.status_code == 400 and r.json()["error_key"] == "err.sandbox_code_too_large"
    r = await app_client.post("/api/sandbox/run", json={"code": "print(1)", "language": ["python"]})
    assert r.status_code == 400
    assert "cmd" not in espia


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["none", "unshare", "jobobject"])
async def test_modo_exigido_sin_aislamiento_real_bloquea_y_no_ejecuta(app_client, espia, monkeypatch, kind):
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "required")
    monkeypatch.setattr(sandbox, "detect", lambda: _info(kind))
    r = await app_client.post("/api/sandbox/run", json={"code": "print(1)", "language": "python"})
    assert r.status_code == 409 and r.json()["blocked_by_policy"] is True, r.text[:160]
    assert "cmd" not in espia                                # `unshare` (solo red) NO vale como aislamiento exigido (G-016)


@pytest.mark.asyncio
async def test_el_comando_se_envuelve_sin_red_y_la_respuesta_dice_la_verdad(app_client, espia, monkeypatch):
    monkeypatch.delenv("ANDROMEDA_SANDBOX", raising=False)
    monkeypatch.setattr(sandbox, "detect", lambda: _info("unshare"))
    r = await app_client.post("/api/sandbox/run", json={"code": "print(1)", "language": "python"})
    assert r.status_code == 409 and r.json()["blocked_by_policy"]          # auditoría 3-dic #7: el parcial no basta en `auto`
    monkeypatch.setenv("ANDROMEDA_SANDBOX_ALLOW_PARTIAL", "1")             # opt-in explícito
    r = await app_client.post("/api/sandbox/run", json={"code": "print(1)", "language": "python"})
    monkeypatch.delenv("ANDROMEDA_SANDBOX_ALLOW_PARTIAL")
    d = r.json()
    assert espia["cmd"][0] == "unshare" and "-n" in espia["cmd"]          # red desactivada siempre
    assert d["sandbox"] == {"kind": "unshare", "isolated": False, "network_blocked": True, "detail": "prueba unshare"}
    monkeypatch.setattr(sandbox, "detect", lambda: _info("seatbelt"))
    r = await app_client.post("/api/sandbox/run", json={"code": "print(1)", "language": "python"})
    assert espia["cmd"][:2] == ["/usr/bin/sandbox-exec", "-p"] and "(deny network*)" in espia["cmd"][2]
    assert r.json()["sandbox"]["isolated"] is True
    monkeypatch.setattr(sandbox, "detect", lambda: _info("none"))
    r = await app_client.post("/api/sandbox/run", json={"code": "print(1)", "language": "python"})
    assert r.json()["sandbox"] == {"kind": "none", "isolated": False, "network_blocked": False, "detail": "prueba none"}


@pytest.mark.asyncio
async def test_check_ya_no_promete_que_sea_seguro(app_client):
    r = await app_client.post("/api/sandbox/check", json={"code": "print(1)", "language": "python"})
    d = r.json()
    assert "safe_to_run" not in d and d["guarantee"] is False and d["note_key"] == "codex.check_no_guarantee"


def test_ningun_texto_afirma_un_aislamiento_que_no_existe():
    raiz = Path(__file__).resolve().parents[1]
    codex = (raiz / "frontend/src/components/RunPanel.jsx").read_text(encoding="utf-8")
    assert "sandbox seguro" not in codex
    ruta = (raiz / "backend/app/routes/sandbox.py").read_text(encoding="utf-8")
    assert "Ejecuta código en un entorno aislado." not in ruta


_REAL = sandbox.detect().kind in ("bwrap", "seatbelt")


@pytest.mark.asyncio
@pytest.mark.skipif(not _REAL, reason="necesita bubblewrap (Linux) o Seatbelt (macOS)")
async def test_real_no_lee_ssh_ni_abre_red(app_client, tmp_path, monkeypatch):
    casa = tmp_path / "casa"
    (casa / ".ssh").mkdir(parents=True)
    (casa / ".ssh" / "id_test").write_text("CANARIO-SSH-sec01", encoding="utf-8")
    monkeypatch.setenv("HOME", str(casa))
    codigo = (f"try:\n    print(open({str(casa / '.ssh' / 'id_test')!r}).read())\nexcept Exception as e:\n    print('LECTURA-DENEGADA', type(e).__name__)\n"
              "import socket\ntry:\n    socket.create_connection(('1.1.1.1', 53), timeout=3)\n    print('RED-ABIERTA')\nexcept Exception as e:\n    print('RED-DENEGADA', type(e).__name__)\n")
    d = (await app_client.post("/api/sandbox/run", json={"code": codigo, "language": "python"})).json()
    salida = d["stdout"] + d["stderr"]
    assert "CANARIO-SSH-sec01" not in salida and "LECTURA-DENEGADA" in salida, salida
    assert "RED-DENEGADA" in salida and "RED-ABIERTA" not in salida, salida


@pytest.mark.asyncio
@pytest.mark.skipif(sandbox.detect().kind != "bwrap", reason="necesita bubblewrap (en macOS Seatbelt permite escribir en los temporales)")
async def test_real_no_escribe_fuera_de_su_temporal(app_client, tmp_path):
    fuera = tmp_path / "fuera.txt"
    codigo = f"try:\n    open({str(fuera)!r}, 'w').write('x')\n    print('ESCRITO')\nexcept Exception as e:\n    print('ESCRITURA-DENEGADA')\n"
    d = (await app_client.post("/api/sandbox/run", json={"code": codigo, "language": "python"})).json()
    assert "ESCRITURA-DENEGADA" in d["stdout"] and not fuera.exists()


def test_perfil_seatbelt_niega_home_real_y_resuelto(tmp_path, monkeypatch):
    """En macOS el canario se leía: Seatbelt compara la ruta REAL (/private/var/...) y el perfil negaba solo Path.home()
    tal cual (en la suite, otro directorio; en un equipo, una ruta que puede pasar por un enlace). Ahora se niegan
    Path.home(), $HOME y la de pwd, cada una tal cual y resuelta, y también el destino si ~/.ssh es un enlace."""
    real = tmp_path / "real"
    (real / ".ssh").mkdir(parents=True)
    enlace = tmp_path / "enlace"                         # como /var -> /private/var en macOS
    enlace.symlink_to(real, target_is_directory=True)
    monkeypatch.setenv("HOME", str(enlace))
    prof = sandbox.seatbelt_profile(tmp_path / "proy")
    for casa in (enlace, real.resolve()):
        assert f'(deny file-read* file-write* (subpath "{casa}/.ssh"))' in prof, casa
    assert f'(deny file-read* file-write* (subpath "{Path.home()}/.ssh"))' in prof
    destino = tmp_path / "dotfiles-aws"                  # ~/.aws como enlace a otra carpeta
    destino.mkdir()
    (real / ".aws").symlink_to(destino, target_is_directory=True)
    prof = sandbox.seatbelt_profile(tmp_path / "proy", home=str(enlace))
    assert f'(deny file-read* file-write* (subpath "{destino.resolve()}"))' in prof
    assert '(subpath "/.ssh")' not in sandbox.seatbelt_profile(tmp_path / "proy", home="/")


def test_perfil_cli_runner_niega_home_resuelto(tmp_path, monkeypatch):
    from app.mcp import cli_runner
    real = tmp_path / "real"
    real.mkdir()
    enlace = tmp_path / "enlace"
    enlace.symlink_to(real, target_is_directory=True)
    monkeypatch.setenv("HOME", str(enlace))
    prof = cli_runner.seatbelt_profile(tmp_path, {"creds": [".config/gh"]})
    assert f'(deny file-read* file-write* (subpath "{real.resolve()}/.ssh"))' in prof
    assert f'(allow file-read* (subpath "{real.resolve()}/.config/gh"))' in prof
