"""NEW-57 — Entornos prestados: EnvironmentProvider con ciclo de vida por llamada (acquire → run → release), local por
defecto, sin huérfanos ante fallos, consentimiento para datos del proyecto, límites. Sin docker real: proveedor simulado."""
import sys
from pathlib import Path

import pytest

from app.code import env_provider as P
from app.code.environments import Env, EnvError


class FakeContainer:
    def __init__(self, booted=False, fail_run=False):
        self.env = Env(id="docker:linux", kind="linux", label="Linux", backend="docker", state="booted" if booted else "stopped",
                       extra={"exe": "docker"})
        self.log, self.fail_run = [], fail_run

    def provider(self):
        def run_exec(env, argv):
            self.log.append(("run", tuple(argv)))
            if self.fail_run:
                raise RuntimeError("se cayó")
            return {"exit_code": 0, "output": "ok", "timeout": False}
        return P.ContainerProvider(finder=lambda: self.env, start=lambda e: self.log.append("start"),
                                   stop=lambda e: self.log.append("stop"), run_exec=run_exec)


def test_local_es_el_predeterminado_y_ejecuta(tmp_path):
    b = P.EnvironmentBroker()
    assert b.default == "local" and [d["name"] for d in b.describe() if d["default"]] == ["local"]
    r = b.call([sys.executable, "-c", "import os; print(os.getcwd())"], root=tmp_path)
    assert r["exit_code"] == 0 and Path(r["output"].strip()) == tmp_path and r["provider"] == "local" and b.active() == []


def test_una_llamada_usa_el_entorno_y_lo_libera():
    fc = FakeContainer()
    b = P.EnvironmentBroker([P.LocalProvider(), fc.provider()])
    r = b.call(["uname"], provider="container")
    assert r["output"] == "ok" and fc.log == ["start", ("run", ("uname",)), "stop"] and b.active() == []
    fc2 = FakeContainer(booted=True)                              # ya estaba en marcha: se deja como estaba
    P.EnvironmentBroker([P.LocalProvider(), fc2.provider()]).call(["uname"], provider="container")
    assert fc2.log == [("run", ("uname",))]


def test_un_fallo_no_deja_huerfanos():
    fc = FakeContainer(fail_run=True)
    b = P.EnvironmentBroker([P.LocalProvider(), fc.provider()])
    with pytest.raises(RuntimeError):
        b.call(["uname"], provider="container")
    assert fc.log[-1] == "stop" and b.active() == []


def test_datos_del_proyecto_consentimiento_y_limites():
    class Remoto(P.LocalProvider):
        name, data_leaves_host = "remoto", True
    fc = FakeContainer()
    b = P.EnvironmentBroker([P.LocalProvider(), fc.provider(), Remoto()])
    for kw, code in (({"provider": "container", "needs_project": True}, "no_project_data"),
                     ({"provider": "remoto", "needs_project": True}, "consent_required"),
                     ({"provider": "nube"}, "unknown_provider")):
        with pytest.raises(EnvError) as e:
            b.call(["x"], **kw)
        assert e.value.code == code
    assert fc.log == []                                            # nada se arrancó
    with pytest.raises(EnvError):
        b.call([], provider="local")
    with pytest.raises(ValueError):
        P.EnvironmentBroker([P.LocalProvider()], default="container")


def test_run_command_del_agente_usa_el_entorno_prestado(tmp_path, monkeypatch):
    from app.agent import commands as C
    from app.agent.tools import ToolContext, ToolError
    from app.core.workspace import Workspace
    fc = FakeContainer()
    monkeypatch.setattr(P, "_BROKER", P.EnvironmentBroker([P.LocalProvider(), fc.provider()]))
    ctx = ToolContext(workspace=Workspace(root=tmp_path), extra={"env_provider": "container"})
    out = C._handler(ctx, {"command": "uname -a"})
    assert out.startswith("[container] código de salida 0") and fc.log == ["start", ("run", ("uname", "-a")), "stop"]
    with pytest.raises(ToolError):
        C._handler(ctx, {"command": "uname", "background": True})
