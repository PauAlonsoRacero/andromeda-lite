"""CC-09 · ningún modo ejecuta un `block`; no existe «saltar»; en ejecución desatendida nada queda esperando."""
import asyncio
from types import SimpleNamespace

import pytest

from app.agent.jobs import JobManager
from app.agent.loop import AgentResult
from app.agent.permissions import MODES, PermissionEngine, Rule
from app.agent.registry import build_registry
from app.core.workspace import Workspace


@pytest.fixture
def ws(tmp_path):
    return Workspace(root=(tmp_path / "w").resolve()) if (tmp_path / "w").mkdir() is None else None


def test_no_existe_saltar_y_un_modo_raro_se_rechaza(ws):
    assert MODES == ("ask", "accept_edits", "auto", "plan")      # «auto» clasifica el riesgo: no se salta nada
    for raro in ("bypass", "skip", "bypassPermissions", "dont_ask", "dontAsk"):
        with pytest.raises(ValueError):
            PermissionEngine(build_registry(), ws, mode=raro)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("tool,args", [("write_file", {"path": "a.txt", "content": "x"}), ("edit_file", {"path": "a.txt", "old": "a", "new": "b"}),
                                       ("read_file", {"path": "a.txt"}), ("delete", {"path": "a.txt"})])
def test_un_block_nunca_se_ejecuta_en_ningun_modo(ws, mode, tool, args):
    reg = build_registry()
    if reg.get(tool) is None:
        pytest.skip(f"{tool} no existe en este registro")
    eng = PermissionEngine(reg, ws, mode=mode, rules=[Rule("block", tool)])
    assert eng.decide(tool, args).action == "deny"


def test_regla_de_permitir_no_levanta_un_block_mas_especifico(ws):
    reg = build_registry()
    eng = PermissionEngine(reg, ws, mode="accept_edits", rules=[Rule("allow", "write_file"), Rule("block", "write_file", "secretos/**")])
    assert eng.decide("write_file", {"path": "secretos/k.txt", "content": "x"}).action == "deny"


def test_desatendido_deniega_sin_esperar(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))

    async def esc():
        jm = JobManager()
        res = {}

        async def f(job):
            job.meta["unattended"] = True
            req = SimpleNamespace(id="r1", extra={}, tool="write_file", args={})
            res["allow"] = await asyncio.wait_for(job.approver(req), 2)             # si esperase, saltaría el timeout
            res["note"] = req.extra.get("note")
            res["pending"] = dict(job.pending)
            return AgentResult(text="ok", rounds=1)
        j = jm.start(f)
        await j.task
        return res
    r = asyncio.run(esc())
    assert r["allow"] is False and "desatendida" in r["note"] and r["pending"] == {}


def test_desatendido_por_entorno(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DENY_INSTEAD_OF_PROMPTING", "1")

    async def esc():
        jm = JobManager()
        out = {}

        async def f(job):
            out["a"] = await asyncio.wait_for(job.approver(SimpleNamespace(id="r2", extra={}, tool="x", args={})), 2)
            return AgentResult(text="", rounds=1)
        await jm.start(f).task
        return out
    assert asyncio.run(esc()) == {"a": False}
