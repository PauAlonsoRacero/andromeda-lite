"""AME-007: cola acotada sin deadlock, <think> con etiquetas partidas y tokens reales (eval_count)."""
import itertools

import pytest
from tests.test_ame_comun_stream_fake import fake_session, lineas, run_stream

from app.core.output_filters import ThinkSplitter

TXT = "<think>x</think>y"


def _visible(trozos):
    f = ThinkSplitter()
    vis = ""
    for t in trozos:
        v, _ = f.feed(t)
        vis += v
    v, _ = f.flush()
    return vis + v


def test_think_todas_las_particiones_muestran_solo_y():
    n = len(TXT)
    for k in range(0, 4):
        for cortes in itertools.combinations(range(1, n), k):
            pts = (0, *cortes, n)
            assert _visible([TXT[a:b] for a, b in zip(pts, pts[1:], strict=False)]) == "y", cortes


def test_think_texto_previo_y_pensamiento():
    f = ThinkSplitter()
    v1, p1 = f.feed("hola <th")
    v2, p2 = f.feed("ink>razono</thi")
    v3, p3 = f.feed("nk> fin")
    assert (v1 + v2 + v3) == "hola  fin" and (p1 + p2 + p3) == "razono"


def test_think_menor_que_literal_no_se_pierde():
    assert _visible(["a < b", " y c"]) == "a < b y c"
    f = ThinkSplitter()
    f.feed("fin <thi")
    assert f.flush() == ("<thi", "")


def test_streaming_cola_acotada_no_se_cuelga(monkeypatch):
    from app.core import streaming
    monkeypatch.setattr(streaming, "_QUEUE_MAX", 2)
    toks = [f"t{i} " for i in range(60)]
    fake_session(monkeypatch, lineas(toks))
    trozos, final = run_stream("hola", {"ollama_url": "http://127.0.0.1:1", "timeout": 5})
    assert "".join(trozos) == "".join(toks) and final is not None


def test_streaming_think_partido_y_tokens_reales(monkeypatch):
    from app.observability import diagnostics as diag
    monkeypatch.setattr(diag, "_enabled", True)
    diag.clear()
    fake_session(monkeypatch, lineas(["<th", "ink>raz", "ono</thi", "nk>Ho", "la"], eval_count=42, eval_duration=2_000_000_000))
    trozos, final = run_stream("hola", {"ollama_url": "http://127.0.0.1:1", "timeout": 5})
    assert "".join(trozos) == "Hola"
    ev = [e for e in diag.get_events(category="ollama") if "generación terminada" in str(e)]
    assert ev and ev[-1]["data"]["tokens"] == 42 and ev[-1]["data"]["trozos"] == 5
    assert ev[-1]["data"]["tokens_por_segundo"] == pytest.approx(21.0)
    assert final["metadata"]["thinking"] == "razono"
