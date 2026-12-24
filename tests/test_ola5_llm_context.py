"""Ola 5 (R1/R5 + scrub del resumen): recorte por bloques, resumen amortizado y sondas sin importar."""
import asyncio
import sys

from app.context.compact import SUMMARY_MARK, SummaryStore, compact_messages
from app.context.layers import trim_history

EST = lambda t: len(t or "") // 4        # noqa: E731


def _hist(n):
    out = []
    for i in range(n):
        out += [{"role": "user", "content": f"u{i} " * 40}, {"role": "assistant", "content": f"a{i} " * 40}]
    return out


def test_recorte_por_bloques_mantiene_el_prefijo_entre_saltos():
    cap, saltos, prev = 600, 0, None
    for n in range(2, 40):
        h = _hist(n)
        r = trim_history(h, cap, EST)
        assert sum(EST(m["content"]) + 4 for m in r) <= cap or len(r) == 1
        if prev is not None and r[0] is not prev[0] and r[0] != prev[0]:
            saltos += 1
        prev = r
    clasico = 0
    prev = None
    for n in range(2, 40):
        r = trim_history(_hist(n), cap, EST, block_fraction=0)
        if prev is not None and r[0] != prev[0]:
            clasico += 1
        prev = r
    assert saltos < clasico / 1.5, (saltos, clasico)             # histéresis: bastantes menos cambios de inicio


def test_ultimo_mensaje_siempre_se_conserva():
    h = _hist(10)
    assert trim_history(h, 5, EST)[-1] == h[-1]


def test_resumen_amortizado_sin_llamadas_extra(tmp_path):
    store, llamadas = SummaryStore(tmp_path / "s.db"), []

    async def resumidor(prev, new):
        llamadas.append(len(new))
        return "resumen"
    h = _hist(30)
    out = []
    for n in range(20, 31):
        msgs = h[: 2 * n]
        c, info = asyncio.run(compact_messages(msgs, store=store, conv="c", summarizer=resumidor, recent_tokens=600, est=EST))
        out.append(c)
    assert len(llamadas) < 6                                    # antes: una por llamada
    assert SUMMARY_MARK in out[-1][0]["content"]


def test_resumen_sin_credenciales(tmp_path):
    from app.core import credentials as cr
    store = SummaryStore(tmp_path / "s.db")

    async def resumidor(prev, new):
        return "la clave es SECRETO-XYZ-123"
    cr._LIVE.add("SECRETO-XYZ-123")
    try:
        c, _ = asyncio.run(compact_messages(_hist(12), store=store, conv="c", summarizer=resumidor, recent_tokens=100, est=EST))
    finally:
        cr._LIVE.discard("SECRETO-XYZ-123")
    assert "SECRETO-XYZ-123" not in c[0]["content"] and "SECRETO-XYZ-123" not in store.get("c")[2]


def test_sondas_no_importan_duckdb_ni_pptx():
    for k in [m for m in sys.modules if m.split(".")[0] in ("duckdb", "pptx")]:
        del sys.modules[k]
    from app.agent import data_sql, presentations
    data_sql.available(), presentations.available()
    assert "duckdb" not in sys.modules and "pptx" not in sys.modules
