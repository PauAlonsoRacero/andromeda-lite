"""CC-02 · hooks: eventos nuevos (compactación, modelo, subagente, aprobación, configuración) con el mismo contrato,
filtro `if`, `onFailure`, vista de solo lectura. Un hook solo restringe; `security` falla cerrado."""
import asyncio
import json
import types

import pytest

from app.agent.hooks import Hook, HookError, HookRunner, validate
from app.core import hook_events as HE
from app.core import hooks as CH


def runner(code=0, out="", timed=False, exc=None, seen=None):
    async def r(argv, cwd, timeout, stdin=None):
        if seen is not None:
            seen.append(json.loads(stdin) if stdin else None)
        if exc:
            raise exc
        return code, out, timed
    return r


@pytest.fixture
def eng():
    e = CH.HookEngine()
    return e


@pytest.fixture(autouse=True)
def limpia():
    antes = list(CH.ENGINE._hooks)
    yield
    CH.ENGINE._hooks = antes


def test_eventos_nuevos_existen_en_los_dos_motores():
    from app.agent import hooks as UH
    for ev in HE.NEW_EVENTS:
        assert ev in CH.EVENTS and ev in UH.EVENTS
    assert {"pre_compact", "model_change", "subagent_start", "permission_request", "config_change"} == set(HE.NEW_EVENTS)
    # el mapa documenta también lo que NO se hace (sin hooks con modelo)
    assert any("prompt/agente" in m["claude_code"] and "rechazado" in m["estado"] for m in HE.EVENT_MAP)


def test_hook_interno_de_compactacion_bloquea_con_motivo():
    def h(p):
        return {"action": "deny", "reason": "hay una revisión abierta"}
    CH.ENGINE.register("no-compactar", "pre_compact", h, kind="security")
    g = asyncio.run(HE.gate("pre_compact", None, extra={"reason": "threshold"}))
    assert not g.allowed and "revisión abierta" in g.reason


def test_hook_de_usuario_de_compactacion_bloquea_con_codigo_2(tmp_path):
    hr = HookRunner([Hook("pre_compact", "guard")], tmp_path, runner(code=2, out="no ahora"))
    g = asyncio.run(HE.gate("pre_compact", hr, extra={"reason": "overflow"}))
    assert not g.allowed and g.reason == "no ahora"


def test_hook_de_usuario_no_concede(tmp_path):
    """Un deny interno no lo levanta un gancho de usuario que «permite»; y `ask` interno sin interfaz = no seguir."""
    CH.ENGINE.register("deny", "pre_compact", lambda p: {"action": "deny", "reason": "interno"}, kind="security")
    permite = HookRunner([Hook("pre_compact", "ok")], tmp_path, runner(code=0, out='{"decision":"allow"}'))
    assert not asyncio.run(HE.gate("pre_compact", permite)).allowed
    CH.ENGINE.register("ask", "permission_request", lambda p: {"action": "ask", "reason": "pide"}, kind="security")
    g = asyncio.run(HE.gate("permission_request", permite, tool="write_file", args={"path": "a"}))
    assert not g.allowed                                    # el gancho de usuario con 0 no aprueba lo pendiente
    # el resultado de un gancho de usuario no tiene forma de conceder
    from app.agent.hooks import HookResult
    assert set(HookResult.__dataclass_fields__) == {"block", "message", "warnings"}


def test_security_interno_que_falla_bloquea_y_telemetry_solo_avisa():
    def roto(p):
        raise RuntimeError("boom")
    CH.ENGINE.register("seg", "pre_compact", roto, kind="security")
    g = asyncio.run(HE.gate("pre_compact", None))
    assert not g.allowed and "falló" in g.reason
    CH.ENGINE.unregister("seg")
    CH.ENGINE.register("tel", "pre_compact", roto, kind="telemetry")
    g = asyncio.run(HE.gate("pre_compact", None))
    assert g.allowed and g.warnings


def test_security_de_usuario_con_plazo_agotado_bloquea_compactacion(tmp_path):
    hr = HookRunner([Hook("pre_compact", "guard", security=True)], tmp_path, runner(timed=True))
    g = asyncio.run(HE.gate("pre_compact", hr))
    assert not g.allowed and "seguridad" in g.reason
    hr2 = HookRunner([Hook("pre_compact", "guard")], tmp_path, runner(timed=True))
    assert asyncio.run(HE.gate("pre_compact", hr2)).allowed


def test_modify_en_evento_nuevo_se_ignora():
    CH.ENGINE.register("mod", "config_change", lambda p: {"action": "modify", "patch": {"x": 1}}, kind="security")
    o = asyncio.run(CH.ENGINE.run("config_change", args={"y": 2}))
    assert o.args == {"y": 2} and any("ignorado" in w for w in o.warnings)


# ── filtro `if` ───────────────────────────────────────────────────────────────────────────────
def test_if_matches_sintaxis_de_reglas():
    assert HE.if_matches("run_command(git *)", "run_command", {"command": "git status"})
    assert not HE.if_matches("run_command(git *)", "run_command", {"command": "rm -rf x"})
    assert HE.if_matches("write_file(docs/*)", "write_file", {"path": "docs/a.md"})
    assert HE.if_matches("fetch_url(@url=*.example.io*)", "fetch_url", {"url": "https://a.example.io/x"})
    assert not HE.if_matches("fetch_url(@url=*.example.io*)", "fetch_url", {"url": "https://evil.com"})
    assert HE.if_matches("edit_file|write_file", "edit_file", {}) and HE.if_matches("", "x", {})
    assert not HE.if_matches("((", "x", {})                 # sintaxis rota: no coincide
    with pytest.raises(ValueError):
        HE.validate_if("a b c(")


def test_filtro_if_en_motor_interno():
    vistos = []
    CH.ENGINE.register("solo-git", "pre_tool", lambda p: vistos.append(p["tool"]) or {"action": "allow"}, when="run_command(git *)")
    asyncio.run(CH.ENGINE.run("pre_tool", tool="run_command", args={"command": "ls"}))
    asyncio.run(CH.ENGINE.run("pre_tool", tool="run_command", args={"command": "git push"}))
    assert vistos == ["run_command"]


def test_filtro_if_en_motor_de_usuario(tmp_path):
    seen = []
    hr = HookRunner([Hook("pre_tool", "x", match="*", when="write_file(docs/*)")], tmp_path, runner(seen=seen))
    asyncio.run(hr.run("pre_tool", "write_file", {"path": "src/a.py"}))
    asyncio.run(hr.run("pre_tool", "write_file", {"path": "docs/a.md"}))
    assert len(seen) == 1 and seen[0]["args"]["path"] == "docs/a.md"
    h = validate({"event": "pre_tool", "command": "echo hi", "if": "write_file(docs/*)", "onFailure": "block"})
    assert h.when == "write_file(docs/*)" and h.on_failure == "block"
    with pytest.raises(HookError):
        validate({"event": "pre_compact", "command": "echo hi", "if": "write_file"})   # evento sin herramienta
    with pytest.raises(HookError):
        validate({"event": "pre_tool", "command": "echo hi", "if": "((("})


# ── onFailure ─────────────────────────────────────────────────────────────────────────────────
def test_on_failure_block_endurece_y_warn_no(tmp_path):
    blk = HookRunner([Hook("pre_tool", "x", on_failure="block")], tmp_path, runner(code=1))
    assert asyncio.run(blk.run("pre_tool", "t")).block
    blk2 = HookRunner([Hook("pre_tool", "x", on_failure="block")], tmp_path, runner(exc=FileNotFoundError("x")))
    assert asyncio.run(blk2.run("pre_tool", "t")).block
    warn = HookRunner([Hook("pre_tool", "x")], tmp_path, runner(code=1))
    r = asyncio.run(warn.run("pre_tool", "t"))
    assert not r.block and r.warnings
    with pytest.raises(HookError):
        validate({"event": "pre_tool", "command": "echo", "mode": "async", "onFailure": "block"})


def test_on_failure_en_motor_interno():
    def roto(p):
        raise RuntimeError("x")
    CH.ENGINE.register("t", "pre_tool", roto, kind="telemetry", on_failure="deny")
    assert asyncio.run(CH.ENGINE.run("pre_tool", tool="x")).action == "deny"
    with pytest.raises(ValueError):
        CH.ENGINE.register("bad", "pre_tool", roto, on_failure="quizá")


# ── /hooks de solo lectura ────────────────────────────────────────────────────────────────────
def test_overview_solo_lectura():
    o = HE.overview([Hook("pre_tool", "echo hi", when="run_command(git *)", on_failure="block")])
    assert o["read_only"] is True
    assert any(h["name"] == "no-secretos-en-salida" for h in o["internal"])
    assert o["user"][0]["if"] == "run_command(git *)" and o["user"][0]["on_failure"] == "block"
    assert "security falla cerrado" in " ".join(o["contract"])


# ── enganche en el bucle ──────────────────────────────────────────────────────────────────────
def test_bucle_bloquea_compactacion_y_emite_evento(tmp_path):
    from app.agent.loop import AgentLoop
    lp = object.__new__(AgentLoop)
    emitted = []
    lp.hooks = HookRunner([Hook("pre_compact", "g")], tmp_path, runner(code=2, out="congelado"))
    lp._emit = lambda **k: emitted.append(k)
    lp._log = lambda *a, **k: None
    assert asyncio.run(lp._compaction_blocked("threshold", [{"role": "user", "content": "hola"}])) is True
    assert any(e.get("type") == "compaction_blocked" and "congelado" in e["text"] for e in emitted)
    lp.hooks = None
    assert asyncio.run(lp._compaction_blocked("threshold", [])) is False
