"""HAR-A06: lecturas independientes de una ronda en paralelo, orden estable; escrituras en serie; cancelación propagada."""
import asyncio
import time

from app.agent import loop as loop_mod
from app.agent.loop import AgentLoop, CancelFlag, ModelReply
from _har_a_comun import ToolContext, call, default_registry, guion, ws  # noqa: F401


def _lento(reg, nombre, espera):
    orig = reg.call

    def call_(name, args, ctx, mode="act"):
        if name == nombre:
            time.sleep(espera)
        return orig(name, args, ctx, mode)
    reg.call = call_
    return reg


def test_tres_lecturas_tardan_como_una_y_conservan_el_orden(ws):  # noqa: F811  (fixture importada de _har_a_comun)
    for n in "abc":
        ws.write(f"{n}.txt", n * 3)
    reg = _lento(default_registry(), "read_file", 0.3)
    chat = guion(ModelReply(tool_calls=[call("read_file", path=f"{n}.txt") for n in "abc"]), ModelReply(content="fin"))
    loop = AgentLoop(reg, chat, ToolContext(ws), max_rounds=4)
    t0 = time.monotonic()
    asyncio.run(loop.run([{"role": "user", "content": "lee"}]))
    dt = time.monotonic() - t0
    assert dt < 0.75, f"serie habría tardado ≥0,9 s; tardó {dt:.2f}"     # medido: ~0,3 s en paralelo frente a 0,9 s en serie
    res = [m for m in chat.vistos[1][0] if m.get("role") == "tool"]
    assert [r["content"].split("\t")[-1].strip() for r in res] == ["aaa", "bbb", "ccc"]


def test_las_escrituras_no_van_en_paralelo(ws):  # noqa: F811  (fixture importada de _har_a_comun)
    loop = AgentLoop(default_registry(), guion(), ToolContext(ws))
    assert loop._parallel_safe(call("read_file", path="a")) and not loop._parallel_safe(call("write_file", path="a", content="x"))


def test_cancelar_corta_el_lote_en_paralelo(ws):  # noqa: F811  (fixture importada de _har_a_comun)
    for n in "ab":
        ws.write(f"{n}.txt", n)
    reg = _lento(default_registry(), "read_file", 3.0)
    cancel = CancelFlag()
    chat = guion(ModelReply(tool_calls=[call("read_file", path="a.txt"), call("read_file", path="b.txt")]), ModelReply(content="no"))
    loop = AgentLoop(reg, chat, ToolContext(ws), max_rounds=4, cancel=cancel)

    async def go():
        asyncio.get_running_loop().call_later(0.2, cancel.set)
        t0 = time.monotonic()
        r = await loop.run([{"role": "user", "content": "lee"}])
        return r, time.monotonic() - t0
    r, dt = asyncio.run(go())
    assert r.cancelled and dt < 2.0 and len(chat.vistos) == 1
    assert loop_mod.MAX_CALLS_PER_ROUND == 8
