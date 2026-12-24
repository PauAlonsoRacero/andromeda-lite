"""Ola 6 (ronda 2, rendimiento LLM): N1 system[0] estable, N2 historial recortado empieza en user, N3 esquemas diferidos,
N4 sin resumen inútil con ventana agotada, R1 tuning, R3 mapa sin tamaños, R10 prioridad al interactivo."""
import asyncio
from types import SimpleNamespace

import pytest

from app.agent.loop import AgentLoop
from app.agent.tools import default_registry
from app.context import compact as cp
from app.context.layers import TRIM_BLOCK_FRACTION, block_fraction_for, trim_history

EST = lambda t, model=None: len(t or "") // 4        # noqa: E731


def _loop(num_ctx=8192, tool_mode="native"):
    lp = AgentLoop.__new__(AgentLoop)
    lp.num_ctx, lp.tool_mode, lp.model, lp.mode, lp.only_tools = num_ctx, tool_mode, "m", "act", None
    lp.meter = SimpleNamespace(estimate=EST)
    lp.registry = default_registry()
    lp.ctx = SimpleNamespace(extra={})
    lp._compact_announced = False
    lp.events = []
    lp._emit = lambda **k: lp.events.append(k)
    return lp


# ── N1 ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_n1_system0_no_se_fusiona_con_resumen_ni_avisos():
    lp = _loop(tool_mode="text")
    base = "BASE ESTABLE. " * 20
    hist = [{"role": "user", "content": "hola"}, {"role": "assistant", "content": "ey"}, {"role": "user", "content": "sigue"}]
    a = lp._fit([{"role": "system", "content": base}, {"role": "system", "content": "[resumen] versión 1"}, *hist], [])
    b = lp._fit([{"role": "system", "content": base}, {"role": "system", "content": "[resumen] versión 2 distinta"},
                 {"role": "system", "content": "HECHO: aviso nuevo"}, *hist], [])
    assert a[0] == b[0] == {"role": "system", "content": base}
    assert "versión 1" in a[1]["content"] and "versión 2" in b[1]["content"] and "aviso nuevo" in b[1]["content"]


def test_n1_base_enorme_se_recorta_con_tope_que_solo_depende_de_num_ctx():
    lp = _loop(num_ctx=2000, tool_mode="text")
    base = "regla larga. " * 400
    b1, r1 = lp._instructions_fit([{"content": base}, {"content": "aviso A"}], None)
    b2, r2 = lp._instructions_fit([{"content": base}, {"content": "otro aviso mucho más largo " * 30}], None)
    assert b1 == b2 and len(b1) // 4 <= int(2000 * 0.15) and r1 == "aviso A"


# ── N2 ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("cap", [120, 200, 333, 500, 777])
def test_n2_historial_recortado_empieza_en_user(cap):
    h = []
    for i in range(30):
        h += [{"role": "user", "content": f"u{i} " * 30},
              {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read_file"}}]},
              {"role": "tool", "content": f"r{i} " * 30},
              {"role": "assistant", "content": f"a{i} " * 30}]
    h.append({"role": "user", "content": "última"})
    for bf in (None, 0, 0.5):
        r = trim_history(h, cap, lambda t: len(t) // 4, block_fraction=bf)
        assert r[0]["role"] == "user" and r[-1] == h[-1]


# ── N3 ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_n3_esquemas_diferidos_con_ventana_pequena_y_find_tools_los_activa():
    lp = _loop(num_ctx=8192)
    completos = lp.registry.schemas("act")
    sch = lp._schemas()
    nombres = [s["function"]["name"] for s in sch]
    assert "find_tools" in nombres and len(sch) < len(completos)
    assert EST(__import__("json").dumps(sch)) < EST(__import__("json").dumps(completos)) / 2
    assert {"read_file", "edit_file", "write_file"} <= set(nombres)                     # el núcleo sigue ahí
    assert nombres == [s["function"]["name"] for s in lp._schemas()]                    # estable entre rondas (prefijo KV)
    dif = [t for t in lp.registry.names("act") if t not in nombres]
    assert dif, "debe haber herramientas diferidas"
    objetivo = dif[0]
    out = lp._find_tools({"query": objetivo.replace("_", " ")})
    assert objetivo in out and objetivo in {s["function"]["name"] for s in lp._schemas()}


def test_n3_ventana_grande_no_difiere_y_se_puede_apagar(monkeypatch):
    lp = _loop(num_ctx=1_000_000)
    assert "find_tools" not in [s["function"]["name"] for s in lp._schemas()]
    monkeypatch.setenv("ANDROMEDA_TOOL_DEFER", "0")
    assert "find_tools" not in [s["function"]["name"] for s in _loop(num_ctx=8192)._schemas()]


def test_n3_herramienta_usada_no_se_vuelve_a_diferir():
    lp = _loop(num_ctx=8192)
    n0 = {s["function"]["name"] for s in lp._schemas()}
    extra = next(t for t in lp.registry.names("act") if t not in n0)
    lp._tools_active = {extra}
    assert extra in {s["function"]["name"] for s in lp._schemas()}


# ── N4 ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_n4_sin_margen_omite_resumen_inutil():
    lp = _loop(num_ctx=4096)
    lp._schemas = lambda: [{"type": "function", "function": {"name": "x", "description": "d" * 20000, "parameters": {}}}]
    msgs = [{"role": "system", "content": "sys"}, *[{"role": "user", "content": "x" * 400} for _ in range(12)]]
    assert lp._sin_margen(msgs) is True
    llamadas = []

    async def resumidor(prev, new):
        llamadas.append(1)
        return "r"
    lp._summarizer, lp.summary_store, lp.conv_id, lp._compactions, lp._thrash_warned = resumidor, None, "c", 0, False
    lp._mask = lambda m, motivo, **k: asyncio.sleep(0, result=m)
    out = asyncio.run(lp._force_compact(msgs))
    assert out == msgs and not llamadas
    assert asyncio.run(lp._precompactar(msgs, [])) == msgs
    lp2 = _loop(num_ctx=32768)
    lp2._schemas = lambda: []
    assert lp2._sin_margen(msgs) is False


# ── R1 tuning ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_r1_tuning_bloque_y_holgura():
    assert block_fraction_for(8192) == 0.5 and block_fraction_for(4096) == 0.5
    assert block_fraction_for(16384) == TRIM_BLOCK_FRACTION == 0.30 and block_fraction_for(None) == TRIM_BLOCK_FRACTION
    assert cp.REUSE_SLACK == 1.0


def test_r1_ensamblador_usa_bloque_grande_con_8k():
    from app.context.layers import ContextAssembler
    est = lambda t: len(t) // 4        # noqa: E731
    h = [{"role": m, "content": "x" * 400} for _ in range(40) for m in ("user", "assistant")]
    a = ContextAssembler(8192, est)
    a.set("system", "s")
    a.set_history(h)
    a.set_turn("t")
    out, _, rep = a.fit()
    hist = next(r for r in rep.layers if r.name == "history")
    assert hist.trimmed and hist.tokens_after <= hist.cap


# ── R3 ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_r3_mapa_no_cambia_al_editar_el_contenido(tmp_path):
    from app.code.project_map import system_layer
    (tmp_path / "a.py").write_text("x")
    antes = system_layer(tmp_path)
    (tmp_path / "a.py").write_text("x" * 5000)
    assert system_layer(tmp_path) == antes and " B)" not in antes


# ── R10 ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_r10_el_fondo_cede_ante_el_interactivo(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SINGLE_MODEL", "1")
    from app.inference import single_model as sm
    orden = []

    async def uso(nombre, bg=False):
        if bg:
            with sm.background():
                async with sm.generation_slot("http://x:1"):
                    orden.append(nombre)
                    await asyncio.sleep(0.01)
        else:
            async with sm.generation_slot("http://x:1"):
                orden.append(nombre)
                await asyncio.sleep(0.01)

    async def main():
        async with sm.generation_slot("http://x:1"):
            c = asyncio.create_task(uso("fondo", bg=True))      # llega primero…
            await asyncio.sleep(0.02)
            b = asyncio.create_task(uso("usuario"))              # …pero el usuario pasa antes
            await asyncio.sleep(0.02)
        await asyncio.gather(b, c)
    asyncio.run(main())
    assert orden == ["usuario", "fondo"] and not sm._interactive_waiting.get("http://x:1")
