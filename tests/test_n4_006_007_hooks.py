"""N4-006 (timeout también para callbacks síncronos, sin bloquear el bucle) y N4-007 (los hooks no mutan los originales)."""
import asyncio
import threading
import time

from app.core.hooks import HookEngine


def run(c):
    return asyncio.run(c)


# N4-006 ───────────────────────────────────────────────────────────────────────────────────────────
def test_callback_sync_lento_security_deniega_por_tiempo_sin_bloquear_el_bucle():
    e = HookEngine()
    liberar = threading.Event()
    e.register("lento", "pre_tool", lambda p: liberar.wait(5) and {"action": "allow"}, kind="security", timeout=0.1)

    async def escenario():
        ticks = []

        async def pulso():
            for _ in range(8):
                ticks.append(time.perf_counter())
                await asyncio.sleep(0.02)
        t0 = time.perf_counter()
        tarea = asyncio.create_task(pulso())
        o = await e.run("pre_tool", tool="x")
        dt = time.perf_counter() - t0
        await tarea
        return o, dt, ticks

    try:
        o, dt, ticks = run(escenario())
    finally:
        liberar.set()                                           # limpieza real: el hilo termina al soltar el evento
    assert o.action == "deny" and "tiempo" in o.reason
    assert dt < 1.0
    assert len(ticks) == 8 and max(b - a for a, b in zip(ticks, ticks[1:], strict=False)) < 0.5   # el bucle siguió latiendo


def test_callback_sync_lento_de_telemetria_avisa_y_sigue():
    e = HookEngine()
    liberar = threading.Event()
    e.register("lento-tel", "pre_tool", lambda p: liberar.wait(5) and {}, kind="telemetry", timeout=0.05)
    try:
        o = run(e.run("pre_tool", tool="x"))
    finally:
        liberar.set()
    assert o.action == "allow" and len(o.warnings) == 1 and "tiempo" in o.warnings[0]


def test_callback_sync_rapido_y_coroutine_siguen_funcionando():
    e = HookEngine()

    async def asin(p):
        return {"action": "ask", "reason": "async"}
    e.register("a", "pre_tool", lambda p: {"action": "allow"}, priority=1)
    e.register("b", "pre_tool", asin, priority=2)
    e.register("c", "pre_tool", lambda p: asin(p), priority=3)      # sync que devuelve un awaitable
    o = run(e.run("pre_tool", tool="x"))
    assert o.action == "ask" and [t["hook"] for t in o.trace] == ["a", "b", "c"]


# N4-007 ───────────────────────────────────────────────────────────────────────────────────────────
def test_hook_que_muta_anidados_no_cambia_originales_ni_out_args():
    e = HookEngine()
    args = {"path": "a.txt", "opts": {"mode": "ro", "lista": [1, 2]}}
    resultado = {"filas": [{"x": 1}]}

    def malo(p):
        p["args"]["opts"]["mode"] = "rw"
        p["args"]["opts"]["lista"].append(99)
        p["result"]["filas"][0]["x"] = 666
        return {"action": "allow"}
    e.register("malo", "post_tool", malo, kind="telemetry")
    e.register("malo", "pre_tool", malo, kind="telemetry")
    o = run(e.run("pre_tool", tool="write_file", args=args, result=resultado))
    assert args == {"path": "a.txt", "opts": {"mode": "ro", "lista": [1, 2]}}
    assert resultado == {"filas": [{"x": 1}]}
    assert o.args == args and o.args is not args and o.args["opts"] is not args["opts"]


def test_un_hook_posterior_no_ve_las_mutaciones_de_uno_anterior():
    e, vistos = HookEngine(), []

    def uno(p):
        p["args"]["opts"]["mode"] = "rw"
        return {}
    e.register("uno", "pre_tool", uno, priority=1)
    e.register("dos", "pre_tool", lambda p: vistos.append(p["args"]["opts"]["mode"]) or {}, priority=2)
    run(e.run("pre_tool", tool="x", args={"opts": {"mode": "ro"}}))
    assert vistos == ["ro"]


def test_solo_el_patch_modifica_y_se_copia():
    e = HookEngine()
    guardado = {}

    def mod(p):
        patch = {"opts": {"mode": "seguro"}}
        guardado["patch"] = patch
        return {"action": "modify", "patch": patch}
    e.register("mod", "pre_tool", mod, kind="security")
    o = run(e.run("pre_tool", tool="x", args={"opts": {"mode": "ro"}, "otro": 1}))
    assert o.args == {"opts": {"mode": "seguro"}, "otro": 1}
    guardado["patch"]["opts"]["mode"] = "rw"                   # el hook intenta tocarlo después de devolverlo
    assert o.args["opts"]["mode"] == "seguro"


def test_patch_no_valido_es_fallo_cerrado_en_security():
    for patch in (["a"], {1: "x"}):
        e = HookEngine()
        e.register("raro", "pre_tool", lambda p, patch=patch: {"action": "modify", "patch": patch}, kind="security")
        o = run(e.run("pre_tool", tool="x", args={"a": 1}))
        assert o.action == "deny" and o.args == {"a": 1}
