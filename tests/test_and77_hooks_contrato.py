"""AND-77 · hooks deterministas: gancho de seguridad que FALLA CERRADO (también comando/URL), evento de inicio de sesión,
«formatea tras editar» (post_tool no modifica el resultado) y contrato único entre agent/hooks.py y core/hooks.py."""
import asyncio
import json
import time

import pytest

from app.agent import hooks as UH
from app.agent.hooks import Hook, HookError, HookRunner, HookStore, validate
from app.agent.loop import AgentLoop, ModelReply
from app.agent.tools import ToolContext, default_registry
from app.core import hooks as CH
from app.core.workspace import Workspace


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    w = Workspace(root=root.resolve())
    w.checkpoint = w.versions.begin("c", "turno", "agente")
    return w


def runner(code=0, out="", timed=False, exc=None, hook=None):
    async def r(argv, cwd, timeout, stdin=None):
        if hook:
            hook(argv, cwd, json.loads(stdin) if stdin else None)
        if exc:
            raise exc
        return code, out, timed
    return r


def guion(*replies):
    it = iter(replies)

    async def chat(messages, opts):
        return next(it)
    return chat


def call(name, **a):
    return {"name": name, "arguments": a}


# ── (1) fallo cerrado de los ganchos de seguridad ─────────────────────────────────────────────────
def test_comando_de_seguridad_con_timeout_bloquea_y_el_no_marcado_solo_avisa(tmp_path):
    seg = HookRunner([Hook("pre_tool", "guard", "write_file", security=True)], tmp_path, runner(timed=True))
    r = asyncio.run(seg.run("pre_tool", "write_file", {"path": "a"}))
    assert r.block and "seguridad" in r.message and not r.warnings
    normal = HookRunner([Hook("pre_tool", "guard", "write_file")], tmp_path, runner(timed=True))
    r = asyncio.run(normal.run("pre_tool", "write_file", {"path": "a"}))
    assert not r.block and any("no bloquea" in w for w in r.warnings)


def test_comando_de_seguridad_que_no_puede_ejecutarse_bloquea(tmp_path):
    seg = HookRunner([Hook("pre_tool", "guard", "*", security=True)], tmp_path, runner(exc=FileNotFoundError("guard")))
    assert asyncio.run(seg.run("pre_tool", "x")).block
    normal = HookRunner([Hook("pre_tool", "guard", "*")], tmp_path, runner(exc=FileNotFoundError("guard")))
    r = asyncio.run(normal.run("pre_tool", "x"))
    assert not r.block and r.warnings


def test_url_de_seguridad_con_timeout_bloquea(tmp_path):
    def lento(url, data, timeout):
        time.sleep(0.8)
        return 0, ""
    url = "http://127.0.0.1:9000/h"
    seg = HookRunner([Hook("pre_tool", "", "*", timeout=0.01, url=url, security=True)], tmp_path, http=lento)
    assert asyncio.run(seg.run("pre_tool", "x")).block
    normal = HookRunner([Hook("pre_tool", "", "*", timeout=0.01, url=url)], tmp_path, http=lento)
    r = asyncio.run(normal.run("pre_tool", "x"))
    assert not r.block and r.warnings


def test_codigo_ajeno_sigue_siendo_aviso_tambien_en_seguridad(tmp_path):
    r = asyncio.run(HookRunner([Hook("pre_tool", "g", "*", security=True)], tmp_path, runner(code=1)).run("pre_tool", "x"))
    assert not r.block and r.warnings


def test_en_el_bucle_el_timeout_de_seguridad_impide_la_herramienta(ws):
    hr = HookRunner([Hook("pre_tool", "guard", "write_file", security=True)], ws.root, runner(timed=True))
    chat = guion(ModelReply("", [call("write_file", path="a.txt", content="hola")]), ModelReply("fin", []))
    asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws), tool_mode="native", mode="act", hooks=hr).run([{"role": "user", "content": "x"}]))
    assert not (ws.root / "a.txt").exists()


def test_validacion_y_persistencia_de_security(tmp_path):
    assert validate({"event": "pre_tool", "command": "guard"}).security is False           # por defecto: comportamiento anterior
    assert validate({"event": "pre_tool", "command": "guard", "security": True}).security is True
    for malo in ({"event": "pre_tool", "command": "g", "security": "si"},
                 {"event": "post_tool", "command": "g", "security": True, "mode": "async"}):
        with pytest.raises(HookError):
            validate(malo)
    st = HookStore(tmp_path / "hooks.json")
    st.save([{"event": "pre_tool", "command": "guard", "security": True}, {"event": "stop", "command": "fin"}])
    h = HookStore(tmp_path / "hooks.json").load()
    assert [x.security for x in h] == [True, False]
    (tmp_path / "hooks.json").write_text(json.dumps({"hooks": [{"event": "pre_tool", "command": "viejo"}]}))   # fichero anterior a AND-77
    assert HookStore(tmp_path / "hooks.json").load()[0].security is False


# ── (2) evento de inicio de sesión ────────────────────────────────────────────────────────────────
def test_session_start_se_dispara_sin_herramienta_y_puede_bloquear(tmp_path):
    vistos = []
    hr = HookRunner([Hook("session_start", "arranque"), Hook("pre_tool", "otro", "*")], tmp_path, runner(hook=lambda a, c, p: vistos.append(p)))
    r = asyncio.run(hr.run("session_start", "", None, {"session": "s1"}))
    assert not r.block and [v["event"] for v in vistos] == ["session_start"] and vistos[0]["session"] == "s1"
    blq = HookRunner([Hook("session_start", "arranque")], tmp_path, runner(code=2, out="no arrancar"))
    r = asyncio.run(blq.run("session_start"))
    assert r.block and r.message == "no arrancar"
    seg = HookRunner([Hook("session_start", "arranque", security=True)], tmp_path, runner(timed=True))
    assert asyncio.run(seg.run("session_start")).block


def test_session_start_validacion():
    assert validate({"event": "session_start", "command": "x"}).event == "session_start"
    for malo in ({"event": "session_start", "command": "x", "mode": "async"},
                 {"event": "session_start", "command": "x", "mcp": {"server": "a", "tool": "b"}}):
        with pytest.raises(HookError):
            validate(malo)


# ── (3) «hook formatea archivo tras edición»: post_tool no puede modificar el resultado ───────────
def test_hook_formatea_el_archivo_tras_la_edicion_sin_tocar_el_resultado(ws):
    visto_por_modelo = []

    def formatear(argv, cwd, payload):
        if payload["event"] == "post_tool":                       # el formateador reescribe el FICHERO en disco
            p = ws.root / payload["args"]["path"]
            p.write_text(p.read_text().replace("x=1", "x = 1"))
    hr = HookRunner([Hook("post_tool", "fmt", "write_file")], ws.root, runner(hook=formatear, code=0, out='{"action": "modify", "patch": {"content": "OTRO"}}'))
    n = []

    async def chat(messages, opts):
        n.append(1)
        if len(n) == 1:
            return ModelReply("", [call("write_file", path="a.py", content="x=1\n")])
        visto_por_modelo.append(json.dumps(messages, ensure_ascii=False))
        return ModelReply("fin", [])
    asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws), tool_mode="native", mode="act", hooks=hr).run([{"role": "user", "content": "x"}]))
    assert (ws.root / "a.py").read_text() == "x = 1\n"            # formateado en disco
    assert "OTRO" not in (ws.root / "a.py").read_text()          # el «patch» del gancho no se aplica
    assert "OTRO" not in visto_por_modelo[0] or "no orden" in visto_por_modelo[0]   # como mucho llega como comentario envuelto (dato)


def test_post_tool_no_tiene_canal_para_modificar_el_resultado():
    assert set(UH.HookResult.__dataclass_fields__) == {"block", "message", "warnings"}     # ni args ni resultado
    eng = CH.HookEngine()
    eng.register("fmt", "post_tool", lambda p: {"action": "modify", "patch": {"result": "OTRO"}}, kind="telemetry")
    out = asyncio.run(eng.run("post_tool", tool="write_file", args={"path": "a"}, result="original"))
    assert not hasattr(out, "result") and out.action == "allow"                      # no existe salida de «resultado»


# ── (4) un solo contrato para los dos motores ─────────────────────────────────────────────────────
def test_contrato_unico_documentado_en_ambos_motores():
    assert "CONTRATO ÚNICO" in UH.__doc__ and "AND-77" in CH.__doc__ and "agent/hooks.py" in CH.__doc__
    assert set(UH.EVENTS) - {"stop"} <= set(CH.EVENTS)                # mismos nombres de evento donde coinciden; stop ≈ post_turn
    assert "post_turn" in CH.EVENTS and "session_start" in UH.EVENTS and "session_start" in CH.EVENTS


def test_mismo_fallo_cerrado_en_los_dos_motores(tmp_path):
    def lento(p):
        time.sleep(0.3)
        return {"action": "allow"}
    eng = CH.HookEngine()
    eng.register("seg", "pre_tool", lento, kind="security", timeout=0.05)
    assert asyncio.run(eng.run("pre_tool", tool="x")).action == "deny"
    eng2 = CH.HookEngine()
    eng2.register("tel", "pre_tool", lento, kind="telemetry", timeout=0.05)
    o = asyncio.run(eng2.run("pre_tool", tool="x"))
    assert o.action == "allow" and o.warnings
    assert asyncio.run(HookRunner([Hook("pre_tool", "g", "*", security=True)], tmp_path, runner(timed=True)).run("pre_tool", "x")).block
