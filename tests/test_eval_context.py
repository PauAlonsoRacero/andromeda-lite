"""§4.3-12 — la parte determinista de eval/context (plomería de ensamblado) corre en CI."""
import asyncio
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("eval_context_run", ROOT / "eval/context/run.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_aguja_orden_duradera_coste_y_truncado():
    m = _load()

    class A:
        mode, model, tag = "sim", "", "test-ci"
    out = asyncio.run(m.main_async(A()))
    assert all(a["needle_in_prompt"] for a in out["needle"]), [a for a in out["needle"] if not a["needle_in_prompt"]]
    assert out["directive"] == {"directive_in_prompt": True, "compacted": True}
    assert out["tool_cost"]["tokens_after_est"] < out["tool_cost"]["tokens_before_est"] * 0.5
    assert out["truncation"] == {"detected": True, "not_flagged_when_far": True}


def test_tras_resumir_se_conserva_literal_lo_reciente_hasta_un_presupuesto(tmp_path):
    from app.context import compact as C
    msgs = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"mensaje {i} " + "x" * 80} for i in range(40)]
    est = lambda t: len(t) // 4        # noqa: E731

    async def summ(prev, new):
        return "R"
    out, info = asyncio.run(C.compact_messages(msgs, store=None, conv="c", keep_recent=2, summarizer=summ, recent_tokens=400, est=est))
    literales = [m for m in out if C.SUMMARY_MARK not in m["content"]]
    assert info["compacted"] and 8 <= len(literales) <= 20 and out[-1] == msgs[-1]
    assert sum(est(m["content"]) + 4 for m in literales) <= 400 + 30
