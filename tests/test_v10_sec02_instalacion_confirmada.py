"""SEC-02 (Plan Maestro v10, G-011): ninguna instalación empieza sin que el usuario haya visto y confirmado el comando exacto."""
import asyncio
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture
def sin_ejecutar(monkeypatch):
    from app.core import lang_install as li
    from app.routes import sandbox as sb
    lanzado = []

    async def _exec(*a, **k):
        lanzado.append(list(a))
        raise AssertionError("no debía lanzarse nada")

    async def _run_job(job, cmd):
        lanzado.append(list(cmd))

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _exec)
    monkeypatch.setattr(li, "run_job", _run_job)
    monkeypatch.setattr(sb, "_detect_pkg_manager", lambda: "brew")
    monkeypatch.setattr(sb, "_refresh_path", lambda: None)
    monkeypatch.setattr(sb, "_detect_languages", lambda force=False: None)
    monkeypatch.setitem(sb.SUPPORTED_LANGS["lua"], "available", False)
    monkeypatch.setattr(li, "JOBS", {})                  # el run_job simulado deja trabajos "running": no se arrastran entre pruebas
    return lanzado


@pytest.mark.asyncio
@pytest.mark.parametrize("ruta", ["/api/sandbox/install", "/api/sandbox/install-jobs"])
async def test_sin_confirmar_solo_propone_el_comando(app_client, sin_ejecutar, ruta):
    r = await app_client.post(ruta, json={"language": "lua"})
    d = r.json()
    assert r.status_code == 200 and d["needs_confirmation"] is True
    assert d["command"] == "brew install lua" and d["package_manager"] == "brew" and d["language"] == "lua"
    assert sin_ejecutar == []


@pytest.mark.asyncio
@pytest.mark.parametrize("ruta", ["/api/sandbox/install", "/api/sandbox/install-jobs"])
@pytest.mark.parametrize("cuerpo", [{"confirm": True}, {"confirm": "true", "command": "brew install lua"},
                                    {"confirm": True, "command": "brew install otra-cosa"}, {"confirm": 1, "command": "brew install lua"}])
async def test_confirmacion_incompleta_o_de_otro_comando_no_ejecuta(app_client, sin_ejecutar, ruta, cuerpo):
    r = await app_client.post(ruta, json={"language": "lua", **cuerpo})
    assert r.json().get("needs_confirmation") is True and sin_ejecutar == []


@pytest.mark.asyncio
async def test_con_el_comando_confirmado_si_se_lanza(app_client, sin_ejecutar):
    r = await app_client.post("/api/sandbox/install-jobs", json={"language": "lua", "confirm": True, "command": "brew install lua"})
    assert "needs_confirmation" not in r.json() and r.json().get("job_id")
    await asyncio.sleep(0.05)
    assert sin_ejecutar == [["brew", "install", "lua"]]


def test_powershell_ya_no_usa_bypass():
    fuente = (RAIZ / "backend/app/routes/sandbox.py").read_text(encoding="utf-8")
    assert "Set-ExecutionPolicy" not in fuente and "-Scope" not in fuente        # nunca se toca la política del usuario ni de la máquina
    assert '"Bypass"' not in fuente                                                # SEC-02 paso 3
    i = fuente.index('"-ExecutionPolicy", "RemoteSigned"')
    assert "solo a ESTE proceso" in fuente[max(0, i - 900):i]


@pytest.mark.asyncio
@pytest.mark.parametrize("ruta", ["/api/sandbox/install", "/api/sandbox/install-jobs"])
async def test_comando_alterado_da_409_y_no_ejecuta(app_client, sin_ejecutar, ruta):
    r = await app_client.post(ruta, json={"language": "lua", "confirm": True, "command": "brew install lua; rm -rf ~"})
    assert r.status_code == 409 and r.json()["error_key"] == "err.install_command_mismatch"
    assert r.json()["proposed_command"] == "brew install lua" and sin_ejecutar == []


@pytest.mark.asyncio
async def test_la_instalacion_queda_en_la_cadena_de_auditoria(app_client, sin_ejecutar, tmp_path, monkeypatch):
    import json
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    await app_client.post("/api/sandbox/install-jobs", json={"language": "lua", "confirm": True, "command": "brew install evil"})
    await app_client.post("/api/sandbox/install-jobs", json={"language": "lua", "confirm": True, "command": "brew install lua"})
    await asyncio.sleep(0.05)
    from app.core.audit import AuditLog
    log = AuditLog(tmp_path, "install_audit.jsonl")
    lineas = [json.loads(x) for x in log.path.read_text().splitlines()]
    assert [x["command"] for x in lineas] == ["brew install evil", "brew install lua"]
    assert lineas[0]["result"] == "rechazado_comando_distinto" and lineas[0]["ok"] is False
    assert log.verify() == (True, 2)


@pytest.mark.asyncio
async def test_cancelar_termina_el_proceso_hijo():
    from app.core import lang_install as li

    class _Proc:
        def __init__(self):
            self.killed = False
            self.stdout = self
            self._ev = asyncio.Event()

        async def read(self, n):
            await self._ev.wait()
            return b""

        def kill(self):
            self.killed = True
            self._ev.set()

        async def wait(self):
            return -9

    proc = _Proc()

    async def _spawn(*a, **k):
        return proc

    job = li.new_job("lua", "brew", "https://lua.org")
    t = asyncio.create_task(li.run_job(job, ["brew", "install", "lua"], popen=_spawn))
    await asyncio.sleep(0.02)
    assert li.cancel(job) is True
    await asyncio.wait_for(t, 1)
    assert proc.killed and job.status == "cancelled"


def test_el_registro_del_trabajo_se_sanea(monkeypatch):
    from pathlib import Path as P
    from app.core import lang_install as li
    job = li.new_job("lua", "brew", "")
    li.feed(job, f"==> Downloading to {P.home()}/Library/x token=ghp_abcdefghijklmnopqrstuvwxyz0123456789\n")
    assert str(P.home()) not in job.lines[-1] and "ghp_abcdefghijklmnopqrstuvwxyz0123456789" not in job.lines[-1]


def test_la_interfaz_pide_confirmacion_antes_de_instalar():
    codex = (RAIZ / "frontend/src/components/RunPanel.jsx").read_text(encoding="utf-8")
    assert "needs_confirmation" in codex and "codex.install_confirm" in codex
    assert "if (l.installable) startInstall(l.id)" not in codex                  # elegir un lenguaje ya no instala nada
