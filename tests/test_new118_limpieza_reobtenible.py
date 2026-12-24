"""NEW-118 — solo se vacían resultados re-obtenibles (solo lectura) y, antes de la primera limpieza, el modelo recibe una ronda
para volcar a memoria lo que deba sobrevivir. La llamada vaciada queda anotada (nombre y argumentos)."""
import asyncio

from app.agent.loop import AgentLoop
from app.context import compact as C


def _msgs(nombres, size=900):
    out = [{"role": "user", "content": "haz cosas"}]
    for i, n in enumerate(nombres):
        out.append({"role": "assistant", "content": "", "tool_calls": [{"function": {"name": n, "arguments": {"path": f"f{i}"}}}]})
        out.append({"role": "tool", "tool_name": n, "content": "x" * size})
    return out


def test_no_vacia_resultados_de_herramientas_con_efectos():
    ms = _msgs(["read_file", "run_command", "write_file", "read_file", "read_file"])
    out, info = C.clear_old_tool_results(ms, keep_last=1, refetchable=lambda n: n == "read_file")
    contenidos = {m["tool_name"]: m["content"] for m in out if m.get("role") == "tool" and m["tool_name"] != "read_file"}
    assert all(C.CLEARED_MARK not in c for c in contenidos.values())          # run_command y write_file intactos
    vaciados = [m for m in out if m.get("role") == "tool" and C.CLEARED_MARK in m["content"]]
    assert len(vaciados) == 2 and info["cleared"] == 2
    assert all("read_file" in m["content"] and "f" in m["content"] for m in vaciados)   # la llamada sigue identificada


def test_ante_la_duda_no_se_vacia():
    def roto(n):
        raise RuntimeError("registro roto")
    out, info = C.clear_old_tool_results(_msgs(["read_file"] * 4), keep_last=1, refetchable=roto)
    assert info["cleared"] == 0


def test_modo_structured_tambien_respeta_lo_no_reobtenible():
    bloque = C.RESULTS_HEADER + "\n" + "\n\n".join(f"[{n}]\n" + "y" * 600 for n in ("read_file", "run_command"))
    ms = [{"role": "user", "content": bloque}, {"role": "user", "content": C.RESULTS_HEADER + "\n[read_file]\nz"}]
    out, _ = C.clear_old_tool_results(ms, keep_last=1, refetchable=lambda n: n == "read_file")
    assert "[run_command]\n" + "y" * 600 in out[0]["content"] and C.CLEARED_MARK in out[0]["content"]


class _T:
    def __init__(self, ro):
        self.read_only = ro


class _Reg:
    def __init__(self, tools):
        self._tools = tools

    def get(self, n):
        return self._tools.get(n)


def _loop(tools):
    lp = AgentLoop.__new__(AgentLoop)
    lp.registry, lp.num_ctx, lp._compactions, lp._thrash_warned = _Reg(tools), 1000, 0, False
    lp.meter, lp.events = object(), []
    lp._emit = lambda **e: lp.events.append(e)
    from app.agent import loop as L
    lp._tokens_of = lambda ms: int((L.CLEAR_AT + L.SUMMARIZE_AT) / 2 * 1000)   # entre limpiar y resumir
    lp._prefix_break = lambda a, b, why: {}
    return lp


def test_aviso_de_memoria_antes_de_la_primera_limpieza_y_solo_una_vez():
    lp = _loop({"read_file": _T(True), "memory_write": _T(False)})
    ms = _msgs(["read_file"] * 5)
    r1 = asyncio.run(lp._save_context(ms))
    assert r1[-1]["role"] == "system" and "memoria" in r1[-1]["content"]
    assert all(C.CLEARED_MARK not in str(m.get("content")) for m in r1)           # esta ronda NO se borra nada
    r2 = asyncio.run(lp._save_context(r1))
    assert any(C.CLEARED_MARK in str(m.get("content")) for m in r2)               # la siguiente sí
    assert [e["type"] for e in lp.events].count("context_memory_warning") == 1


def test_sin_herramientas_de_memoria_limpia_directamente():
    lp = _loop({"read_file": _T(True)})
    r = asyncio.run(lp._save_context(_msgs(["read_file"] * 5)))
    assert any(C.CLEARED_MARK in str(m.get("content")) for m in r)
    assert lp._refetchable("read_file") and not lp._refetchable("desconocida")
