"""AD4 BE-04 — estabilidad del prefijo estático entre turnos (caché KV local). Sin Ollama: se mide el texto que se enviaría."""
from __future__ import annotations

import asyncio
import copy
from pathlib import Path

from app.agent.base_prompt import base_system_layer
from app.agent.tools import default_registry
from app.core import prefix_telemetry as pt
from app.core.prompt_builder import PromptParts

N = 20


def _turn(i: int, *, system: str, tools: list[dict], conv="ad4-conv") -> dict:
    """Un turno como lo ve la telemetría: partes estáticas + historial creciente + mensaje nuevo."""
    hist = "\n".join(f"u{j}: pregunta {j}\na{j}: respuesta {j}" for j in range(i))
    return {"herramientas": pt.canonical_json(tools), "sistema": system, "skill": "", "historial": hist, "mensaje": f"pregunta {i}"}


def _real_static():
    sysm = base_system_layer(Path("/tmp/ws"), model="m1")
    return sysm, default_registry().schemas()


def _observe_all(turns, legit=None):
    out = []
    for i, t in enumerate(turns):
        r = pt.observe("c-20", {k: v for k, v in t.items()}, legit_changes=(legit or {}).get(i), version=pt.version_tag())
        out.append(r)
    return out


def setup_function(_f):
    pt.invalidate()


def test_20_turnos_prefijo_estatico_identico_byte_a_byte_con_codigo_real():
    sysm, tools = _real_static()
    turns = [_turn(i, system=base_system_layer(Path("/tmp/ws"), model="m1"), tools=default_registry().schemas()) for i in range(N)]
    assert len({t["sistema"].encode() for t in turns}) == 1 and len({t["herramientas"].encode() for t in turns}) == 1
    assert pt.check_stability(turns) == {"stable": True, "turns": N, "first_break": None}
    assert pt.volatile_in(sysm) == []                                   # ni hora ni uuid en el sistema
    res = _observe_all(turns)
    assert [r["primer_corte"] for r in res[1:]] == ["historial"] * (N - 1)       # lo único que cambia es el historial (normal)
    assert not any(r["evitable"] for r in res)


def test_cambio_de_hora_en_el_sistema_falla_la_prueba_y_es_evitable():
    sysm, tools = _real_static()
    turns = [_turn(i, system=sysm if i < 7 else sysm + " Son las 14:05:33.", tools=tools) for i in range(N)]
    r = pt.check_stability(turns)
    assert r["stable"] is False and r["first_break"]["turn"] == 7 and r["first_break"]["segment"] == "sistema"
    assert pt.volatile_in(sysm + " 2026-12-07 14:05:33") != []
    res = _observe_all(turns)
    assert res[7]["primer_corte"] == "sistema" and res[7]["evitable"] is True


def test_cambio_solo_de_espaciado_ahora_se_detecta():
    sysm, tools = _real_static()
    turns = [_turn(0, system=sysm, tools=tools), _turn(1, system=sysm.replace(". ", ".  ", 1), tools=tools)]
    assert sysm.replace(". ", ".  ", 1) != sysm and pt.segment_hash(turns[0]["sistema"]) == pt.segment_hash(turns[1]["sistema"])   # el hash normalizado no lo veía
    assert pt.check_stability(turns)["stable"] is False
    r = _observe_all(turns)[1]
    assert r["primer_corte"] == "sistema" and r["evitable"] is True


def test_cambio_legitimo_no_cuenta_como_ruptura():
    sysm, tools = _real_static()
    turns = [_turn(i, system=sysm if i < 5 else sysm + "\n- Conector nuevo activado.", tools=tools) for i in range(10)]
    assert pt.check_stability(turns)["stable"] is False
    assert pt.check_stability(turns, allowed={5: {"sistema"}})["stable"] is True
    assert _observe_all(turns, legit={5: {"sistema"}})[5]["evitable"] is False


def test_orden_de_herramientas_rompe_y_la_normalizacion_lo_arregla():
    _s, tools = _real_static()
    assert len(tools) > 3
    revertido = list(reversed(tools))                                   # un conector tardío cambia el orden de registro
    t0, t1 = _turn(0, system="S", tools=tools), _turn(1, system="S", tools=revertido)
    assert pt.check_stability([t0, t1])["first_break"]["segment"] == "herramientas"
    _m, o0 = pt.normalize_request([], {"tools": tools})
    _m, o1 = pt.normalize_request([], {"tools": revertido})
    assert o0["tools"] == o1["tools"] and pt.canonical_json(o0["tools"]) == pt.canonical_json(o1["tools"])
    assert sorted(map(pt.canonical_json, o0["tools"])) == sorted(map(pt.canonical_json, tools))      # mismo contenido, solo orden


def test_normalizar_args_de_tool_calls_sin_mutar_la_entrada():
    msgs = [{"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "f", "arguments": {"b": 1, "a": {"z": 1, "y": 2}}}}]}]
    orig = copy.deepcopy(msgs)
    out, _o = pt.normalize_request(msgs, {})
    assert msgs == orig and list(out[0]["tool_calls"][0]["function"]["arguments"]) == ["a", "b"]
    assert list(out[0]["tool_calls"][0]["function"]["arguments"]["a"]) == ["y", "z"]


def test_make_chat_apagado_por_defecto_y_normaliza_con_el_interruptor(monkeypatch):
    from app.agent import ollama_chat
    visto = []

    class FakeBackend:
        def __init__(self, *a, **k): ...
        async def chat(self, m, o):
            visto.append(o.get("tools"))
            return "ok"
    monkeypatch.setattr(ollama_chat, "OllamaBackend", FakeBackend)
    tools = [{"function": {"name": "b"}}, {"function": {"name": "a"}}]
    monkeypatch.delenv("ANDROMEDA_PREFIX_NORMALIZE", raising=False)
    assert asyncio.run(ollama_chat.make_chat("http://x", "m")([], {"tools": tools})) == "ok" and visto[-1] == tools
    monkeypatch.setenv("ANDROMEDA_PREFIX_NORMALIZE", "1")
    assert asyncio.run(ollama_chat.make_chat("http://x", "m")([], {"tools": tools})) == "ok"
    assert [t["function"]["name"] for t in visto[-1]] == ["a", "b"] and [t["function"]["name"] for t in tools] == ["b", "a"]


def test_prompt_builder_real_20_turnos_sin_cortes_evitables():
    sysm, _t = _real_static()
    cortes = []
    for i in range(N):
        p = PromptParts(notice=sysm, history="\n".join(f"u{j}" for j in range(i)), message=f"q{i}")
        p.meta["conv_key"] = "pb-20"
        p.render()
        cortes.append(p.meta["prefix"])
    assert not any(c["evitable"] for c in cortes)
    assert all(c["primer_corte"] in (None, "historial") for c in cortes)


def test_hallazgo_guia_de_craft_depende_del_texto_reciente():
    """Caracterización (no es mi fichero): routes/agent.py añade guidance_for(_recent) como capa system; cambia con los mensajes."""
    from app.core.craft import guidance_for
    a, b = guidance_for("hola"), guidance_for("hazme una página web con html")
    assert a != b          # una capa de sistema distinta entre turnos rompe el prefijo de todo lo que va detrás
