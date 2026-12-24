"""AND-70 (cableado): `run_command` / segundo plano con perfil `red-limitada` vía proxy local (bwrap). Default OFF.
bwrap real solo con /usr/bin/python3 (se salta si no arranca). macOS/Windows: no cubiertos."""
import asyncio
import os
import shutil
import subprocess

import pytest

from app.agent import background, commands, sandbox
from app.agent.tools import ToolError
from app.core import credentials as cr
from app.core import egress_proxy as ep
from app.mcp import isolation_profiles as iso

BASE_PY = "/usr/bin/python3"


def _si(kind="bwrap"):
    return sandbox.SandboxInfo(kind, kind != "none", "project", True, "minimal", kind)


@pytest.fixture
def dd(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.delenv("ANDROMEDA_WORKSPACE", raising=False)
    monkeypatch.delenv("ANDROMEDA_EGRESS_PROXY", raising=False)
    monkeypatch.setattr(sandbox, "detect", lambda: _si("bwrap"))
    yield tmp_path
    ep.stop_all()


def _perfil(doms=("api.example.com",)):
    iso.assign("tool", "run_command", "red-limitada", list(doms))


def _cuenta(dd):
    monkey = cr.Broker(dd / "egress_credentials.json", getter=lambda k: "tok-super-secreto-123")
    return monkey.connect("github", "c", "K")


def test_sin_interruptor_sigue_negada_y_sin_cambios(dd):
    _perfil()
    net, why = sandbox.tool_profile_gate("run_command")
    assert why and "contenedor" in why                                  # como antes
    with pytest.raises(ToolError):
        asyncio.run(commands.run_argv(["echo", "x"], dd))
    assert sandbox.native_egress("run_command") == {}
    assert ep._REG == {}                                                # ningún proxy levantado


def test_con_interruptor_solo_bwrap(dd, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_EGRESS_PROXY", "1")
    _perfil()
    assert sandbox.tool_profile_gate("run_command") == (False, None)
    monkeypatch.setattr(sandbox, "detect", lambda: _si("seatbelt"))
    net, why = sandbox.tool_profile_gate("run_command")
    assert why and "contenedor" in why                                  # macOS: sigue negada
    monkeypatch.setattr(sandbox, "detect", lambda: _si("bwrap"))
    iso.assign("tool", "run_command", "sin-red")                        # otros perfiles: sin cambios
    assert sandbox.tool_profile_gate("run_command") == (False, None) and sandbox.native_egress("run_command") == {}


class _FakeProc:
    returncode = 0
    stdout = None
    stdin = None

    async def wait(self):
        return 0


def _capturar(monkeypatch):
    visto = {}

    async def fake(*argv, **kw):
        visto["argv"], visto["env"], visto["kw"] = list(argv), kw.get("env"), kw

        class P(_FakeProc):
            class stdout:                                               # noqa: N801
                @staticmethod
                async def read(n):
                    return b""
        return P()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake)
    return visto


def test_run_argv_pasa_egress_sock_y_entorno_minimo_con_grant(dd, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_EGRESS_PROXY", "1")
    monkeypatch.setenv("SECRETO_AJENO", "no-debe-pasar")
    _perfil()
    acc = _cuenta(dd)
    monkeypatch.setattr(ep, "credential_broker", lambda: cr.Broker(dd / "egress_credentials.json", getter=lambda k: "tok-super-secreto-123"))
    visto = _capturar(monkeypatch)
    specs = [{"ref": acc.ref, "host": "api.example.com", "kind": "api", "env_name": "EXAMPLE_TOKEN"}]
    asyncio.run(commands.run_argv(["/bin/true"], dd, extra={"egress_grants": specs, "permission_decision": "allow"}))
    a = visto["argv"]
    assert "--share-net" not in a and "--clearenv" not in a             # el entorno llega por el proceso, no por --setenv
    assert ep.SANDBOX_SOCK in a and "tok-super-secreto-123" not in " ".join(a)
    assert set(visto["env"]) <= {"PATH", "HOME", "LANG", "EXAMPLE_TOKEN"} and "EXAMPLE_TOKEN" in visto["env"]
    assert "SECRETO_AJENO" not in visto["env"] and visto["env"]["EXAMPLE_TOKEN"] == "tok-super-secreto-123"


def test_sin_decision_allow_no_se_emite_ni_se_toca_el_almacen(dd, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_EGRESS_PROXY", "1")
    _perfil()
    llamado = []
    monkeypatch.setattr(ep, "credential_broker", lambda: llamado.append(1))
    visto = _capturar(monkeypatch)
    specs = [{"ref": "cred:x", "host": "api.example.com", "kind": "api", "env_name": "EXAMPLE_TOKEN"}]
    for dec in (None, "ask", "deny"):
        with pytest.raises(ToolError, match="credencial"):
            asyncio.run(commands.run_argv(["/bin/true"], dd, extra={"egress_grants": specs, "permission_decision": dec}))
    assert llamado == [] and "argv" not in visto


def test_sin_grants_entorno_de_siempre_y_con_proxy(dd, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_EGRESS_PROXY", "1")
    _perfil()
    visto = _capturar(monkeypatch)
    asyncio.run(commands.run_argv(["/bin/true"], dd))
    assert "--clearenv" in visto["argv"] and ep.SANDBOX_SOCK in visto["argv"]
    assert visto["env"] == commands.minimal_env()


def test_skill_con_red_limitada_no_usa_el_proxy(dd, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_EGRESS_PROXY", "1")
    _perfil()
    assert commands.egress_plan(_si(), {}, skill_net=True) == {}


def test_grant_env_valida_nombres_valores_y_caducidad(dd):
    acc = _cuenta(dd)
    b = cr.Broker(dd / "egress_credentials.json", getter=lambda k: "tok-super-secreto-123")
    mk = lambda **kw: ep.issue_scoped(b, acc.ref, decision="allow", host="api.example.com", allowed_domains=["api.example.com"], **kw)  # noqa: E731
    assert ep.grant_env([mk(kind="api", env_name="EXAMPLE_TOKEN")], ["api.example.com"]) == {"EXAMPLE_TOKEN": "tok-super-secreto-123"}
    for mala in ("PATH", "LD_PRELOAD", "PYTHONPATH", "HTTPS_PROXY", "BASH_ENV", "HOME"):
        with pytest.raises(cr.CredentialError):
            ep.grant_env([mk(kind="api", env_name=mala)], ["api.example.com"])
    g = mk(kind="git")
    assert set(ep.grant_env([g], ["api.example.com"])) == {"GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0", "GIT_TERMINAL_PROMPT"}
    with pytest.raises(cr.CredentialError):
        ep.grant_env([g], ["otro.example.com"])                         # host fuera de la allowlist
    vieja = ep.ScopedGrant("r", "api.example.com", "api", 1.0, {"X_TOKEN": "v"})
    with pytest.raises(cr.CredentialError):
        ep.grant_env([vieja], ["api.example.com"], now=2.0)
    raro = ep.ScopedGrant("r", "api.example.com", "api", 9e12, {"X_TOKEN": "a\nb"})
    with pytest.raises(cr.CredentialError):
        ep.grant_env([raro], ["api.example.com"])


def test_segundo_plano_cablea_y_stop_all_para_el_proxy(dd, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_EGRESS_PROXY", "1")
    _perfil()
    capt = {}

    class FakeP:
        pid = 99999
        stdout = None

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0
    monkeypatch.setattr(background.subprocess, "Popen", lambda full, **kw: (capt.update(argv=full, env=kw["env"]) or FakeP()))
    monkeypatch.setattr(background.threading, "Thread", lambda **kw: type("T", (), {"start": lambda s: None})())
    monkeypatch.setattr("app.core.processes.register", lambda *a, **k: None)
    background.start(["/bin/true"], dd, command="x")
    assert ep.SANDBOX_SOCK in capt["argv"] and "--share-net" not in capt["argv"]
    assert "tool:run_command" in ep._REG
    background.stop_all()
    assert "tool:run_command" not in ep._REG                            # el proxy se detiene con los procesos


def test_segundo_plano_default_off_sigue_denegando(dd):
    _perfil()
    with pytest.raises(ToolError):
        background.start(["/bin/true"], dd)


# ── bwrap real ───────────────────────────────────────────────────────────────
def test_bwrap_real_entrega_solo_las_variables_del_grant(dd, monkeypatch):
    if not (shutil.which("bwrap") and os.path.exists(BASE_PY)):
        pytest.skip("sin bwrap o sin /usr/bin/python3")
    monkeypatch.setenv("ANDROMEDA_EGRESS_PROXY", "1")
    _perfil()
    acc = _cuenta(dd)
    monkeypatch.setattr(ep, "credential_broker", lambda: cr.Broker(dd / "egress_credentials.json", getter=lambda k: "tok-super-secreto-123"))
    plan = sandbox.native_egress("run_command", _si(), specs=[{"ref": acc.ref, "host": "api.example.com", "kind": "api",
                                                                  "env_name": "EXAMPLE_TOKEN"}], decision="allow",
                                 base_env={"PATH": "/usr/bin:/bin", "HOME": "/x", "TMPDIR": "/host/tmp", "SECRETO_AJENO": "z"},
                                 bridge_python=BASE_PY)
    ws = dd / "ws"
    ws.mkdir()
    argv = sandbox.wrap_argv([BASE_PY, "-c", "import os;print(','.join(sorted(k for k in os.environ if k in "
                              "('EXAMPLE_TOKEN','SECRETO_AJENO','TMPDIR','HTTPS_PROXY'))))"], ws, _si(), network=False, **plan["kwargs"])
    r = subprocess.run(argv, capture_output=True, text=True, timeout=60, env=plan["env"], stdin=subprocess.DEVNULL)
    if r.returncode != 0 and "EXAMPLE_TOKEN" not in r.stdout:
        pytest.skip(f"bwrap no arranca aquí: {r.stderr[:120]}")
    assert r.stdout.strip() == "EXAMPLE_TOKEN,HTTPS_PROXY"              # el token sí; SECRETO_AJENO y TMPDIR del anfitrión no
