"""15.5 — roturas de prefijo medibles: desde qué mensaje se reescribe y cuántos tokens se recalculan; aparecen en el panel de salud."""
from app.context.compact import clear_old_tool_results, first_change
from app.eventlog.health import aggregate


def test_first_change():
    a = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}, {"role": "tool", "content": "x" * 900}]
    assert first_change(a, a) == 3
    b = [dict(m) for m in a]; b[2]["content"] = "corto"
    assert first_change(a, b) == 2
    assert first_change(a, a[:1]) == 1


def test_limpiar_solo_cambia_a_partir_del_primer_resultado_viejo():
    msgs = [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}]
    for n in range(4):
        msgs += [{"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": f"{n}.py"}}}]},
                 {"role": "tool", "content": "linea\n" * 300, "tool_name": "read_file"}]
    nuevos, info = clear_old_tool_results(msgs)
    assert info["cleared"] == 2 and first_change(msgs, nuevos) == 3          # las capas ①–⑤ (system/user) quedan intactas


def test_el_panel_cuenta_roturas_y_coste():
    ev = lambda **p: {"type": "compaction", "run_id": "r", "payload": p}      # noqa: E731
    a = aggregate([ev(kind="context_clear", prefix_break_at=3, recomputed_tokens=1200, reason="threshold"),
                   ev(kind="compacted", prefix_break_at=2, recomputed_tokens=800, reason="summarize"), ev(kind="context_clear", cleared=1)])
    assert a["prefix_breaks"] == {"threshold": 1, "summarize": 1} and a["prefix_break_recomputed_tokens"] == 2000
