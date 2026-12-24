"""decide_adapter: modelos con canal de razonamiento (gemma4) emiten '</channel>' primero; la etiqueta está en el token siguiente."""
import asyncio
from types import SimpleNamespace as NS

from app.core import decide_adapter as DA


def _dec(seq_by_max):
    d = DA.OllamaDecider.__new__(DA.OllamaDecider)
    d.model, d.backend_id = "m", "ollama"
    llamadas = []

    class A:
        async def complete(self, msgs, model, *, logprobs_top=None, max_tokens=None, **_):
            llamadas.append(max_tokens)
            return NS(logprobs=seq_by_max(max_tokens))
    d.adapter = A()
    return d, llamadas


def test_marcador_primero_se_salta():
    marc = {"token": "</channel>", "top": [{"token": "</channel>", "logprob": -0.01}]}
    lab = {"token": "B", "top": [{"token": "B", "logprob": -0.1}, {"token": "A", "logprob": -2.5}]}
    d, ll = _dec(lambda mt: [marc] if mt == 1 else [marc, lab])
    r = asyncio.run(d.generate("p", max_tokens=1, top_logprobs=5))
    assert r["top_logprobs"][0]["token"] == "B" and ll == [1, 1 + DA._EXTRA_MARCADOR]


def test_sin_marcador_una_sola_llamada():
    lab = {"token": "A", "top": [{"token": "A", "logprob": -0.1}]}
    d, ll = _dec(lambda mt: [lab])
    r = asyncio.run(d.generate("p", max_tokens=1, top_logprobs=5))
    assert r["top_logprobs"][0]["token"] == "A" and ll == [1]


def test_es_marcador():
    assert all(DA._es_marcador({"token": t}) for t in ["</channel>", "<|channel>", "", " "])
    assert not any(DA._es_marcador({"token": t}) for t in ["A", "B", "01", "yes"])
