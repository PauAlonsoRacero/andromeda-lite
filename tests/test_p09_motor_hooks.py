"""P9: motor de hooks interno — orden, deny que corta, modify que cambia argumentos (y la política los ve), timeout,
fallo de telemetría vs seguridad, plugins apagados, y conexión con el bucle del agente."""
import asyncio

import pytest

from app.core.hooks import ENGINE, HookEngine


def run(c):
    return asyncio.run(c)


def test_orden_por_prioridad_y_registro():
    e, vistos = HookEngine(), []
    for nombre, pr in [("b", 50), ("a", 10), ("c", 50)]:
        e.register(nombre, "pre_tool", lambda p, n=nombre: vistos.append(n) or {"action": "allow"}, priority=pr)
    o = run(e.run("pre_tool", tool="x"))
    assert vistos == ["a", "b", "c"] and [t["hook"] for t in o.trace] == ["a", "b", "c"]
    assert all("ms" in t for t in o.trace)


def test_deny_corta_la_cadena():
    e, vistos = HookEngine(), []
    e.register("corta", "pre_tool", lambda p: {"action": "deny", "reason": "no"}, kind="security", priority=1)
    e.register("despues", "pre_tool", lambda p: vistos.append(1) or {}, priority=2)
    o = run(e.run("pre_tool", tool="x"))
    assert o.action == "deny" and o.reason == "no" and vistos == []


def test_modify_cambia_argumentos_para_los_siguientes():
    e, vistos = HookEngine(), []
    e.register("normaliza", "pre_tool", lambda p: {"action": "modify", "patch": {"path": "seguro.txt"}}, priority=1)
    e.register("mira", "pre_tool", lambda p: vistos.append(p["args"]["path"]) or {}, priority=2)
    o = run(e.run("pre_tool", tool="write_file", args={"path": "../fuera.txt", "content": "x"}))
    assert o.args == {"path": "seguro.txt", "content": "x"} and vistos == ["seguro.txt"]


def test_timeout_y_fallos_segun_tipo():
    e = HookEngine()

    async def lento(p):
        await asyncio.sleep(1)
        return {}
    e.register("lento-tel", "pre_tool", lento, kind="telemetry", timeout=0.05)
    e.register("roto-tel", "pre_tool", lambda p: 1 / 0, kind="telemetry")
    o = run(e.run("pre_tool", tool="x"))
    assert o.action == "allow" and len(o.warnings) == 2 and "tiempo" in o.warnings[0]
    e.register("lento-seg", "pre_tool", lento, kind="security", timeout=0.05)
    assert run(e.run("pre_tool", tool="x")).action == "deny"


def test_accion_no_valida_es_fallo():
    e = HookEngine()
    e.register("raro", "pre_tool", lambda p: {"action": "conceder"}, kind="security")
    assert run(e.run("pre_tool", tool="x")).action == "deny"


def test_hooks_de_plugin_apagados_por_defecto():
    with pytest.raises(PermissionError):
        HookEngine().register("p", "pre_tool", lambda p: {}, kind="plugin")
    with pytest.raises(ValueError):
        HookEngine().register("p", "inventado", lambda p: {})


def test_integrado_no_deja_salir_secretos():
    o = run(ENGINE.run("pre_tool", tool="write_file", args={"path": "a.txt", "content": "clave sk-abcdefghijklmnopqrstu123"}))
    assert o.action == "deny"
    assert run(ENGINE.run("pre_tool", tool="read_file", args={"path": "a.txt"})).action == "allow"


def test_bucle_del_agente_aplica_modify_antes_de_la_politica(tmp_path):
    """El argumento que ve la política es el MODIFICADO: un hook no puede colar una ruta que la política no vería."""
    from app.agent.loop import AgentLoop, ModelReply
    from app.agent.registry import build_registry
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace
    vistos = []
    ENGINE.register("test-modify", "pre_tool", lambda p: {"action": "modify", "patch": {"path": "cambiado.txt"}}
                    if p["tool"] == "write_file" else {}, priority=5)
    try:
        respuestas = iter([ModelReply("", [{"name": "write_file", "arguments": {"path": "orig.txt", "content": "x"}}]),
                           ModelReply("hecho")])

        async def chat(messages, opts):
            return next(respuestas)

        def autoriza(name, args):
            vistos.append(dict(args))
            return True, ""
        ws = Workspace(tmp_path)
        loop = AgentLoop(build_registry(), chat, ToolContext(ws), authorize=autoriza)
        asyncio.run(loop.run([{"role": "user", "content": "escribe"}]))
        assert vistos and vistos[0]["path"] == "cambiado.txt"
        assert (tmp_path / "cambiado.txt").exists() and not (tmp_path / "orig.txt").exists()
    finally:
        ENGINE.unregister("test-modify")
