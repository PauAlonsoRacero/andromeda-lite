"""Maestro 12 · Ola 1 A: AND-196 (tool_guard), AND-229 (json_repair), AND-240 (propiedades), AND-197 (tool_flow), AND-198."""
from __future__ import annotations

import asyncio
import json
import random

import pytest

from app.agent.json_repair import (apply_schema, parse_json, parse_partial, repair_for_schema, tool_effectful_ok)
from app.agent.reasoning_policy import apply_reasoning_policy
from app.agent.tool_flow import FlowSpec, FlowState
from app.agent.tool_guard import (GuardStats, canonical_calls, guard_inference, rescue_mistral, validate_call, tool_names,
                                  MAX_RETRIES)
from app.agent.tool_parse import ModelReply
from app.core.rag_tool import verify_citations

TOOLS = [
    {"type": "function", "function": {"name": "get_weather", "description": "d", "parameters": {
        "type": "object", "properties": {"city": {"type": "string"}, "days": {"type": "integer"}}, "required": ["city"]}}},
    {"type": "function", "function": {"name": "read_file", "description": "d", "parameters": {
        "type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
]
NAMES = {"get_weather", "read_file"}
CANON = {"name": "get_weather", "arguments": {"city": "Roma"}}


def run(c):
    return asyncio.run(c)


# ── AND-229 ──────────────────────────────────────────────────────────────────
def test_valid_json_identical():
    for v in ({"a": 1, "b": [1, 2, {"c": None}]}, [1, "x"], {"k": "日本語 ñ"}):
        for ea in (True, False):
            r = parse_json(json.dumps(v, ensure_ascii=ea))
            assert r.ok and r.value == v and not r.repaired


@pytest.mark.parametrize("txt,exp", [
    ('{"a": 1,}', {"a": 1}),
    ("{'a': 'x'}", {"a": "x"}),
    ("{a: 1, b: true}", {"a": 1, "b": True}),
    ('{"a": True, "b": None}', {"a": True, "b": None}),
    ('```json\n{"a": 1}\n```', {"a": 1}),
    ('Claro, aquí va: {"a": 1} espero que sirva', {"a": 1}),
    ('{"a": 1, // nota\n "b": /* x */ 2}', {"a": 1, "b": 2}),
    ('{"a": "日本", "b": [1, 2', {"a": "日本", "b": [1, 2]}),
    ('{"a": 1, "b": "tex', {"a": 1, "b": "tex"}),
    ('{"a": 1, "b":', {"a": 1, "b": None}),
])
def test_repairs(txt, exp):
    r = parse_json(txt)
    assert r.ok and r.value == exp and r.repaired


def test_strict_mode_rejects_and_truncated_flag():
    assert not parse_json('{"a": 1,}', mode="strict").ok
    assert parse_json('{"a": 1}', mode="strict").ok
    r = parse_json('{"a": [1, 2')
    assert r.truncated and r.needs_approval_display
    assert not parse_json("sin json").ok and not parse_json("{").value


def test_schema_guided():
    sch = {"type": "object", "properties": {"n": {"type": "integer"}, "f": {"type": "boolean"}, "m": {"type": "string", "default": "x"}},
           "required": ["n"], "additionalProperties": False}
    r = repair_for_schema('{"n": "3", "f": "true", "zz": 1}', sch)
    assert r.ok and r.value == {"n": 3, "f": True, "m": "x"} and r.repaired
    assert not repair_for_schema('{"f": true}', sch).ok          # falta obligatorio
    assert not repair_for_schema('{"n": "abc"}', sch).ok
    v, _, e = apply_schema({"n": 1}, sch)
    assert v["n"] == 1 and not e


def test_effectful_needs_display_and_partial_never_executable():
    r = parse_json('{"path": "a",}')
    assert not tool_effectful_ok(r, effectful=True, shown_to_user=False)
    assert tool_effectful_ok(r, effectful=True, shown_to_user=True)
    assert tool_effectful_ok(r, effectful=False, shown_to_user=False)
    assert tool_effectful_ok(parse_json('{"path": "a"}'), effectful=True, shown_to_user=False)
    t = parse_json('{"path": "a", "x": [1')
    assert not tool_effectful_ok(t, effectful=True, shown_to_user=True)
    assert parse_partial('{"a": 1}')["executable"] is False and parse_partial('{"a": 1, "b"')["executable"] is False


# ── AND-196 ──────────────────────────────────────────────────────────────────
def test_three_formats_same_canonical_call():
    fmts = [
        '```json\n{"name": "get_weather", "arguments": {"city": "Roma"}}\n```',
        '[TOOL_CALLS]get_weather{"city": "Roma"}',
        '<tool_call>{"name": "get_weather", "arguments": {"city": "Roma"}}</tool_call>',
        '<function=get_weather><parameter=city>Roma</parameter></function>',
    ]
    for f in fmts:
        calls, resc = canonical_calls(ModelReply(content=f), NAMES)
        assert calls == [CANON] and resc == 1, f
    assert rescue_mistral('[TOOL_CALLS] [{"name": "get_weather", "arguments": {"city": "Roma"}}]', NAMES) == [CANON]


def _infer_seq(replies, log):
    it = iter(replies)

    async def infer(msgs, tools):
        log.append(list(msgs))
        return next(it)
    return infer


def test_nonexistent_tool_retried_and_not_returned():
    log, st = [], GuardStats()
    bad = ModelReply(content="", tool_calls=[{"name": "borrar_todo", "arguments": {}}])
    good = ModelReply(content='[TOOL_CALLS]get_weather{"city": "Roma"}')
    r = run(guard_inference(_infer_seq([bad, good], log), [{"role": "user", "content": "x"}], TOOLS, model="m1", stats=st))
    assert r.calls == [CANON] and r.retries == 1 and r.rescued == 1 and not r.error
    assert log[1][-1]["role"] == "tool" and "no existe" in log[1][-1]["content"]
    assert st.snapshot()["m1"] == {"requests": 1, "rescued": 1, "retries": 1, "exhausted": 0, "invalid_calls": 1}


def test_cap_then_clear_error():
    log, st = [], GuardStats()
    bad = ModelReply(content="", tool_calls=[{"name": "nope", "arguments": {}}])
    r = run(guard_inference(_infer_seq([bad] * 10, log), [], TOOLS, model="m", stats=st))
    assert r.error and r.calls == [] and len(log) == MAX_RETRIES + 1 and st.snapshot()["m"]["exhausted"] == 1


def test_no_tools_skips_layer_and_plain_text_passes():
    log = []
    r = run(guard_inference(_infer_seq([ModelReply(content="hola")], log), [], None))
    assert r.content == "hola" and len(log) == 1
    r = run(guard_inference(_infer_seq([ModelReply(content="hola")], []), [], TOOLS))
    assert r.content == "hola" and r.calls == []


def test_respond_synthetic_optional():
    rep = ModelReply(content="", tool_calls=[{"name": "respond", "arguments": {"message": "hola"}}])
    r = run(guard_inference(_infer_seq([rep], []), [], TOOLS, synthetic_respond=True))
    assert r.responded and r.content == "hola" and r.calls == []
    r = run(guard_inference(_infer_seq([rep] * 5, []), [], TOOLS))               # apagada por defecto: «respond» no existe
    assert r.error


def test_missing_required_and_unreadable_attempt_retry():
    log = []
    r = run(guard_inference(_infer_seq([ModelReply(content="", tool_calls=[{"name": "get_weather", "arguments": "{}"}]),
                                        ModelReply(content="[TOOL_CALLS]???"), ModelReply(content='{"name":"read_file","arguments":{"path":"a"}}')],
                                       log), [], TOOLS))
    assert r.calls == [{"name": "read_file", "arguments": {"path": "a"}}] and r.retries == 2


# ── AND-240: propiedades con generador propio y semilla fija (hypothesis no está instalado) ──
def _gen_invalid(rng: random.Random) -> ModelReply:
    k = rng.randrange(8)
    valid = json.dumps({"name": "get_weather", "arguments": {"city": "Roma"}}, ensure_ascii=False)
    if k == 0:
        return ModelReply(content=valid[:rng.randrange(1, len(valid) - 1)])                  # cortada por max tokens
    if k == 1:
        return ModelReply(content="", tool_calls=[{"name": "".join(rng.choice("abc_xyz") for _ in range(8)), "arguments": {}}])
    if k == 2:
        return ModelReply(content="", tool_calls=[{"name": "get_weather", "arguments": {"city": rng.choice([1, None, [], {}, True])}}])
    if k == 3:
        return ModelReply(content="", tool_calls=[{"name": "get_weather", "arguments": rng.choice(["{{", "[1]", "no", 5])}])
    if k == 4:
        return ModelReply(content="".join(rng.choice('{}[]"\':,<>=`abc ') for _ in range(rng.randrange(0, 60))))
    if k == 5:
        return ModelReply(content='[TOOL_CALLS]' + "".join(rng.choice('{}[]"abc:, ') for _ in range(rng.randrange(0, 40))))
    if k == 6:
        return ModelReply(content="", tool_calls=[{"name": "read_file", "arguments": {"path": rng.choice([3, None, ["a"]])}}])
    return ModelReply(content="", tool_calls=[{"arguments": {"city": "x"}}])


def test_property_invalid_outputs_never_yield_calls():
    rng, specs = random.Random(240), tool_names(TOOLS)
    for _ in range(3000):
        log = []
        n = [0]
        reply = _gen_invalid(rng)

        async def infer(msgs, tools, reply=reply, n=n):
            n[0] += 1
            return reply
        r = run(guard_inference(infer, [], TOOLS, stats=GuardStats()))
        assert n[0] <= MAX_RETRIES + 1                                    # el reintento respeta el tope
        for c in r.calls:                                                 # lo que sale es siempre válido
            assert validate_call(c, specs) == []
        if not r.calls:                                                   # sin llamada: o texto legítimo o error visible
            assert r.error or not r.error and r.content is not None


def test_property_repair_never_raises_and_valid_identity():
    rng = random.Random(229)
    alphabet = '{}[]"\':,/*\\ \n<>`TrueNoneabc1.-é日'
    for _ in range(4000):
        s = "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 80)))
        r = parse_json(s)
        assert r.ok == (r.value is not None or r.ok)
        if r.ok:
            assert isinstance(r.value, (dict, list, int, float, str, bool, type(None)))
            json.dumps(r.value)                                           # re-serializable
    for _ in range(2000):
        v = {"k%d" % i: rng.choice([rng.random(), "ñ日", None, [1, {"z": "w"}], True]) for i in range(rng.randrange(0, 5))}
        assert parse_json(json.dumps(v)).value == v and not parse_json(json.dumps(v)).repaired


def test_property_truncations_never_executable_when_effectful():
    rng = random.Random(7)
    base = json.dumps({"path": "a/b.txt", "content": "hola ñ", "opts": [1, 2, 3]})
    for _ in range(base.__len__() - 1):
        cut = base[:rng.randrange(1, len(base) - 1)]
        r = parse_json(cut)
        if r.ok and r.truncated:
            assert not tool_effectful_ok(r, effectful=True, shown_to_user=True)


def test_property_citations_with_unknown_ids_rejected():
    rng = random.Random(53)
    valid = {"d1a2b3c4", "daabbccdd"}
    for _ in range(1000):
        ids = ["d" + "".join(rng.choice("0123456789abcdef") for _ in range(8)) for _ in range(rng.randrange(1, 4))]
        ok, malas, n = verify_citations(" ".join(f"[{i}]" for i in ids), valid)
        assert ok == (not malas) and set(malas) == {i for i in ids if i not in valid}


# ── AND-197 ──────────────────────────────────────────────────────────────────
def test_flow_order_and_terminal():
    st = FlowState(FlowSpec(required=("plan", "edit"), prereqs={"edit": ("plan",)}, terminal="finish"))
    assert "plan" in st.check("edit")                      # fuera de orden: no se ejecuta
    assert st.check("plan") is None
    st.done("plan")
    assert st.check("edit") is None
    assert "edit" in st.check("finish") and "finish" in st.check_finish()
    st.done("edit")
    assert st.check("finish") is None and not st.finished
    st.done("finish")
    assert st.finished and st.check_finish() is None and st.check("plan")


def test_flow_without_spec_is_free():
    st = FlowState(None)
    assert st.check("x") is None and st.check_finish() is None
    st.done("x")
    assert st.check("y") is None


# ── AND-198 ──────────────────────────────────────────────────────────────────
def test_reasoning_policy():
    msgs = [{"role": "user", "content": "q"}, {"role": "assistant", "content": "<think>a</think>r1", "thinking": "t1"},
            {"role": "user", "content": "q2"}, {"role": "assistant", "content": "r2", "thinking": "t2"}]
    out, tr = apply_reasoning_policy(msgs)
    assert all("thinking" not in m for m in out) and out[1]["content"] == "r1" and len(tr) == 2
    out, tr = apply_reasoning_policy(msgs, "last")
    assert "thinking" not in out[1] and out[3]["thinking"] == "t2" and len(tr) == 1
    out, tr = apply_reasoning_policy(msgs, "all")
    assert out == msgs and tr == []
    out, tr = apply_reasoning_policy(msgs, "none", native_blocks_required=True)
    assert out == msgs and tr == []
    assert msgs[1]["thinking"] == "t1"                      # no muta la entrada
