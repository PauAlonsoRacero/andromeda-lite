"""Menú de lenguajes de Codex: instalación con progreso real, reintento de ya instalado, fallo de sudo y cancelación."""
import asyncio
import sys
from pathlib import Path

import pytest

from app.core import lang_install as li

FAKE = str(Path(__file__).parent / "fixtures" / "fake_pm.py")


def test_apt_da_porcentaje_exacto_en_dos_tramos():
    assert li.parse_progress("dlstatus:1:40.0:Descargando", "apt") == {"pct": 20.0, "stage": "download"}
    assert li.parse_progress("pmstatus:python3:100.0:Instalando", "apt") == {"pct": 100.0, "stage": "install"}
    assert li.parse_progress("Reading package lists", "apt") is None


def test_winget_y_brew_leen_el_porcentaje_de_la_barra():
    assert li.parse_progress("  ████▒▒  45 %", "winget")["pct"] == 45.0
    assert li.parse_progress("######## 62.5%", "brew")["pct"] == 62.5
    assert li.parse_progress("==> Downloading https://x", "brew") is None
    assert li.parse_progress("150 %", "winget") is None                      # fuera de rango: no se inventa


def test_el_progreso_nunca_retrocede_y_no_llega_a_100_antes_de_verificar():
    j = li.InstallJob(id="a", language="go", pm="apt")
    for chunk in ("dlstatus:1:80.0:x\n", "dlstatus:1:20.0:x\n", "pmstatus:p:100.0:x\n"):
        antes = j.pct
        li.feed(j, chunk)
        assert j.pct >= antes
    assert j.pct <= 99.0 and j.exact


def test_las_ordenes_son_no_interactivas():
    import pytest                                                            # SEC-02 (v10): Andromeda nunca usa sudo
    with pytest.raises(ValueError):
        li.build_command("apt", "golang")
    assert "--disable-interactivity" in li.build_command("winget", "GoLang.Go")
    assert li.build_command("brew", "go") == ["brew", "install", "go"]


def _job(pm):
    return li.InstallJob(id="t", language="go", pm=pm)


def _spawn(modo):
    async def spawn(*_cmd, **kw):
        return await asyncio.create_subprocess_exec(sys.executable, FAKE, modo, stdout=kw["stdout"], stderr=kw["stderr"])
    return spawn


def test_trabajo_completo_con_apt_falso():
    j = _job("apt")
    asyncio.run(li.run_job(j, ["x"], popen=_spawn("apt")))
    assert j.status == "done" and j.exact and j.pct >= 50


def test_trabajo_con_winget_falso_lee_retornos_de_carro():
    j = _job("winget")
    asyncio.run(li.run_job(j, ["x"], popen=_spawn("winget")))
    assert j.status == "done" and j.exact
    assert any("Instalado" in x for x in j.lines)


def test_fallo_de_sudo_se_explica_y_no_se_cuelga():
    j = _job("apt")
    asyncio.run(li.run_job(j, ["x"], popen=_spawn("fail")))
    assert j.status == "error" and j.message == "sudo"


def test_cancelar_mata_el_proceso():
    async def main():
        j = _job("winget")
        t = asyncio.create_task(li.run_job(j, ["x"], popen=_spawn("slow")))
        for _ in range(100):
            await asyncio.sleep(0.05)
            if j.proc is not None and j.pct > 0:
                break
        assert li.cancel(j) is True
        await asyncio.wait_for(t, 5)
        return j
    j = asyncio.run(main())
    assert j.status == "cancelled"


@pytest.mark.asyncio
async def test_rutas_instalar_ya_disponible_y_lenguaje_desconocido(app_client):
    r = await app_client.post("/api/sandbox/install-jobs", json={"language": "cobol"})
    assert r.status_code == 400
    r = await app_client.post("/api/sandbox/install-jobs", json={"language": "python"})
    assert r.json().get("already") is True                                    # python está donde corren los tests
    r = await app_client.get("/api/sandbox/install-jobs/nope")
    assert r.status_code == 404
    langs = (await app_client.get("/api/sandbox/languages")).json()
    assert "package_manager" in langs and all("installable" in x for x in langs["languages"])
