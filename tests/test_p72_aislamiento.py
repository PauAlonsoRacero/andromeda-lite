"""P72 — conformidad de aislamiento por plataforma."""
import asyncio
import os
import sys
import time
from pathlib import Path

import pytest

from app.core import isolation as iso
from app.core.workspace import _resolve_inside


def test_rutas_hostiles_rechazadas(tmp_path):
    (tmp_path / "a").mkdir()
    r = iso.conformance_paths(tmp_path, _resolve_inside)
    assert all(r.values()), [p for p, ok in r.items() if not ok]


def test_host_nunca_se_presenta_como_aislado():
    for k in ("none", "off", "jobobject", "unshare", "wsl"):
        assert iso.contract(k)["isolated"] is False, k
    assert iso.contract("bwrap")["isolated"] and iso.contract("seatbelt")["isolated"]
    assert iso.contract("bwrap", network_allowed=True)["isolated"] is False          # con red ya no es «sin red»


def test_garantia_ausente_bloquea_con_motivo():
    assert iso.require(iso.contract("bwrap"), {"fs_confined", "net_blocked"}) is None
    m = iso.require(iso.contract("unshare"), {"fs_confined", "net_blocked"})
    assert "escritura confinada" in m and "red" not in m.split(":")[1]
    assert "red bloqueada" in iso.require(iso.contract("jobobject"), {"net_blocked"})


def test_reinicio_con_estado_desconocido():
    c = iso.contract(None)
    assert c["isolated"] is False and c["fs_write"] == "desconocido" and iso.require(c, {"net_blocked"})


def test_backend_configurado_pero_detenido():
    class R:
        returncode = 1
    inv = iso.inventory(which=lambda e: "/usr/bin/docker" if e == "docker" else None, run=lambda argv: R())
    c = [x for x in inv if x["backend"] == "container"][0]
    assert c["estado"] == "detenido" and c["isolated"] is False
    assert [x for x in inv if x["backend"] == "host"][0]["isolated"] is False


def test_credencial_ausente_y_red_denegada(monkeypatch):
    from app.agent import commands, sandbox
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_" + "x" * 30)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-" + "y" * 30)
    env = commands.minimal_env()
    assert "GITHUB_TOKEN" not in env and "OPENAI_API_KEY" not in env
    argv = sandbox.wrap_argv(["true"], Path("."), sandbox.SandboxInfo("bwrap", True, "project", True, "minimal", ""), network=False)
    assert "--share-net" not in argv and "--unshare-all" in argv
    assert "(deny network*)" in sandbox.seatbelt_profile(Path("."), home="/Users/x", network=False)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX: grupo de procesos")
def test_proceso_descendiente_muere_al_expirar_y_al_cancelar(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "off")
    from app.agent import commands
    pidf = tmp_path / "pid"
    code = ("import subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
            f"open({str(pidf)!r},'w').write(str(p.pid)); time.sleep(30)")

    def vivo(pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        try:
            return "Z" not in Path(f"/proc/{pid}/status").read_text(encoding="utf-8").split("State:")[1][:4]
        except OSError:
            return True                                     # sin /proc (macOS): basta con kill(0)

    t0 = time.time()
    r = asyncio.run(asyncio.wait_for(commands.run_argv([sys.executable, "-c", code], tmp_path, timeout=1.5), 15))
    assert r[2] is True and time.time() - t0 < 10                              # antes: colgado hasta que moría el nieto
    time.sleep(0.3)
    assert not vivo(int(pidf.read_text()))
    pidf.unlink()

    async def cancelar():
        t = asyncio.create_task(commands.run_argv([sys.executable, "-c", code], tmp_path, timeout=60))
        for _ in range(100):
            await asyncio.sleep(0.05)
            if pidf.exists() and pidf.read_text():
                break
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
    asyncio.run(cancelar())
    time.sleep(0.3)
    assert not vivo(int(pidf.read_text()))
