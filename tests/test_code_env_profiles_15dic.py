"""Perfiles de entorno por carpeta de Andromeda Code (15-dic): validación (sin secretos ni variables reservadas), guion de
preparación con huella, aplicación a los comandos del agente (variables, sin red) y rutas HTTP."""
import asyncio

import pytest

from app.code import env_profiles as P


def test_valida_y_rechaza_secretos_y_reservadas():
    p = P.validate({"runtime": "local", "network": "off", "vars": "NODE_ENV=test\n# comentario\nAPP_MODE='dev'", "setup": "npm ci\n\n# x"})
    assert p["vars"] == {"NODE_ENV": "test", "APP_MODE": "dev"} and p["setup"] == ["npm ci"] and p["network"] == "off"
    for vars_, code in (({"API_KEY": "x"}, "secret_var"), ({"GITHUB_TOKEN": "x"}, "secret_var"), ({"PATH": "/x"}, "reserved_var"),
                        ({"LD_PRELOAD": "/x.so"}, "reserved_var"), ({"DYLD_INSERT_LIBRARIES": "x"}, "reserved_var"),
                        ({"NODE_OPTIONS": "--require x"}, "reserved_var"), ({"bad-name": "x"}, "bad_var_name"),
                        ({"OK": "a\nb"}, "bad_var_value"), ({"URL": "postgres://u:supersecreta1234@h/db"}, "secret_var"),
                        ({"X": "ghp_" + "a" * 36}, "secret_var")):
        with pytest.raises(P.ProfileError) as e:
            P.validate({"vars": vars_})
        assert e.value.code == code, vars_
    with pytest.raises(P.ProfileError):
        P.validate({"runtime": "nube"})
    with pytest.raises(P.ProfileError):
        P.validate({"network": "full"})                                 # no hay «red total» por perfil


def test_guion_bloqueado_se_rechaza():
    with pytest.raises(P.ProfileError) as e:
        P.validate({"setup": ["rm -rf /"]})
    assert e.value.code == "blocked_setup"


def test_almacen_predeterminado_y_listo_por_huella(tmp_path):
    st = P.ProfileStore(tmp_path)
    a = st.put("f1", "dev", {"vars": {"NODE_ENV": "test"}, "setup": ["npm ci"]})
    assert a["default"] is True and a["ready"] is False
    st.set_status("f1", "dev", {"ok": True, "hash": P.setup_hash(st.get("f1", "dev")), "steps": []})
    assert st.public("f1", "dev")["ready"] is True
    st.put("f1", "dev", {"vars": {"NODE_ENV": "test"}, "setup": ["npm install"]})        # guion distinto → hay que preparar otra vez
    assert st.public("f1", "dev")["ready"] is False
    st.put("f1", "sin-red", {"network": "off"})
    assert st.resolve("f1", None)["name"] == "dev" and st.resolve("f1", "sin-red")["network"] == "off"
    st.set_default("f1", "sin-red")
    assert st.resolve("f1", None)["name"] == "sin-red"
    with pytest.raises(P.ProfileError):
        st.put("f1", "Mal Nombre", {})
    assert st.delete("f1", "sin-red") and st.folder("f1")["default"] == "dev"


def test_preparacion_para_en_el_primer_fallo_y_tapa_secretos(tmp_path):
    prof = P.validate({"setup": ["echo uno", "false", "echo tres"]})
    llamadas = []

    def runner(argv, runtime, root, timeout, extra):
        llamadas.append(argv)
        if argv[0] == "false":
            return {"exit_code": 1, "output": "fallo con token ghp_" + "b" * 36}
        return {"exit_code": 0, "output": "ok"}
    r = P.run_setup(prof, tmp_path, runner=runner)
    assert r["ok"] is False and len(llamadas) == 2 and r["hash"] == P.setup_hash(prof)
    assert "ghp_" not in r["steps"][1]["output"] and "[oculto:" in r["steps"][1]["output"]


def test_variables_del_perfil_llegan_al_comando_y_no_pisan_path(tmp_path):
    from app.agent.commands import _with_profile
    (tmp_path / ".venv" / "bin").mkdir(parents=True)
    (tmp_path / ".venv" / "bin" / "python").write_text("")
    (tmp_path / ".venv" / "pyvenv.cfg").write_text("home = /usr/bin\n")
    extra = P.command_env({"vars": {"NODE_ENV": "test", "PATH": "/malo"}}, tmp_path)
    env = _with_profile({"PATH": "/usr/bin", "HOME": "/h"}, {"env_profile_env": extra})
    assert env["NODE_ENV"] == "test" and "/malo" not in env["PATH"] and env["HOME"] == "/h"
    assert _with_profile({"PATH": "/usr/bin"}, {}) == {"PATH": "/usr/bin"}


def test_sin_red_no_ejecuta_si_no_se_puede_aislar(tmp_path, monkeypatch):
    from app.agent import commands, sandbox
    from app.agent.tools import ToolError
    info = sandbox.SandboxInfo(kind="none", available=False, writes="unrestricted", network_blocked=False, reads="unrestricted",
                               detail="sin aislamiento")
    monkeypatch.setattr(sandbox, "detect", lambda: info)
    monkeypatch.setattr(sandbox, "blocked_by_policy", lambda i: None)
    monkeypatch.setattr(sandbox, "tool_profile_gate", lambda n: (None, None))
    monkeypatch.setattr(sandbox, "wrap_argv", lambda argv, cwd, info=None, **k: argv)
    with pytest.raises(ToolError, match="sin red"):
        asyncio.run(commands.run_argv(["echo", "x"], tmp_path, extra={"env_profile_net": "off"}))


def test_capa_de_sistema_resume_sin_valores():
    p = dict(P.validate({"vars": {"NODE_ENV": "test"}, "network": "off", "setup": ["npm ci"]}), name="dev")
    capa = P.system_layer(p)
    assert "NODE_ENV" in capa and "test" not in capa.replace("NODE_ENV", "") and "SIN RED" in capa and "SIN PREPARAR" in capa


@pytest.fixture
def cli(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    proy = tmp_path / "proy"
    proy.mkdir()
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws0"))
    (tmp_path / "ws0").mkdir()
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}
        j = c.post("/api/code/folders", headers=h, json={"path": str(proy)}).json()
        yield c, h, (j.get("id") or j["folder"]["id"]), proy


def test_rutas_de_perfiles(cli, monkeypatch):
    c, h, fid, proy = cli
    assert c.get("/api/code/env-profiles?folder=nope", headers=h).status_code == 400
    r = c.put(f"/api/code/env-profiles/{fid}/dev", headers=h, json={"vars": "NODE_ENV=test", "setup": "echo hola"})
    assert r.status_code == 200 and r.json()["profile"]["ready"] is False
    bad = c.put(f"/api/code/env-profiles/{fid}/dev", headers=h, json={"vars": {"OPENAI_API_KEY": "x"}})
    assert bad.status_code == 400 and bad.json()["error_key"] == "envp.e_secret_var"
    lst = c.get(f"/api/code/env-profiles?folder={fid}", headers=h).json()
    assert lst["default"] == "dev" and {x["name"] for x in lst["runtimes"]} >= {"local"}
    assert c.post(f"/api/code/env-profiles/{fid}/dev/setup", headers=h, json={}).status_code == 428
    monkeypatch.setattr(P, "_broker_runner", lambda argv, rt, root, to, extra: {"exit_code": 0, "output": "hola"})
    s = c.post(f"/api/code/env-profiles/{fid}/dev/setup", headers=h, json={"confirm": True})
    assert s.status_code == 200 and s.json()["profile"]["ready"] is True and s.json()["status"]["steps"][0]["output"] == "hola"
    assert c.post(f"/api/code/env-profiles/{fid}/nope/default", headers=h).status_code == 404
    assert c.post(f"/api/code/env-profiles/{fid}/dev/default", headers=h).status_code == 200
    assert c.delete(f"/api/code/env-profiles/{fid}/dev", headers=h).status_code == 200
    assert c.delete(f"/api/code/env-profiles/{fid}/dev", headers=h).status_code == 404


def test_el_trabajo_del_agente_usa_el_perfil(cli, monkeypatch):
    import app.routes.agent as ar
    from app.agent import capabilities as caps_mod
    from app.agent.loop import ModelReply
    c, h, fid, proy = cli
    c.put(f"/api/code/env-profiles/{fid}/dev", headers=h, json={"vars": {"NODE_ENV": "test"}, "network": "off"})
    vistos = []

    async def chat(messages, opts):
        vistos.append(messages)
        return ModelReply("ok")
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: chat)

    async def caps(*a, **k):
        return caps_mod.ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)
    assert c.post("/api/agent/jobs", headers=h, json={"messages": [{"role": "user", "content": "hola"}], "model": "m", "folder_id": fid,
                                                       "env_profile": "nope"}).status_code == 400
    r = c.post("/api/agent/jobs", headers=h, json={"messages": [{"role": "user", "content": "hola"}], "model": "m", "folder_id": fid})
    assert r.status_code == 200
    import time
    fin = time.time() + 10
    while not vistos and time.time() < fin:
        time.sleep(0.05)
    sistema = "\n".join(m["content"] for m in vistos[0] if m["role"] == "system")
    assert "perfil «dev»" in sistema and "SIN RED" in sistema
