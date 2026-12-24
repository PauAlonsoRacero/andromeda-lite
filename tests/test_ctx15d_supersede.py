"""CTX-15D-1: resultados sustituidos u obsoletos salen del contexto sin modelo (context/supersede.py) y entran en mask_observations."""
from app.context.compact import derive_policy, mask_observations
from app.context.supersede import STALE_MARK, SUPERSEDED_MARK, elide_superseded

BIG = "línea de código\n" * 40


def _call(name, **args):
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}


def _res(text):
    return {"role": "tool", "content": text}


def _conv(*pares, tail=4):
    msgs = [{"role": "user", "content": "tarea"}]
    for (name, args, text) in pares:
        msgs += [_call(name, **args), _res(text)]
    msgs += [{"role": "user", "content": f"relleno {i}"} for i in range(tail)]
    return msgs


def test_duplicado_identico_se_sustituye_sin_archivo():
    msgs = _conv(("search_files", {"query": "iva"}, BIG), ("search_files", {"query": "iva"}, BIG))
    out, info = elide_superseded(msgs, archive=lambda n, t: "x-12345678")
    assert info["duplicates"] == 1 and info["elided"] == 1
    assert out[2]["content"].startswith(SUPERSEDED_MARK) and "read_tool_result" not in out[2]["content"]   # sigue literal más abajo
    assert out[4]["content"] == BIG
    assert msgs[2]["content"] == BIG                                    # no muta la entrada


def test_relectura_manda_la_posterior():
    msgs = _conv(("read_file", {"path": "./a.py"}, BIG), ("read_file", {"path": "a.py"}, BIG + "nuevo\n"))
    out, info = elide_superseded(msgs, archive=lambda n, t: "read_file-1a2b3c4d")
    assert info["rereads"] == 1
    assert "read_file-1a2b3c4d" in out[2]["content"] and out[4]["content"].endswith("nuevo\n")


def test_lectura_obsoleta_tras_escritura_fuera_de_lo_protegido():
    msgs = _conv(("read_file", {"path": "a.py"}, BIG), ("edit_file", {"path": "a.py", "old": "x", "new": "y"}, "ok"))
    out, info = elide_superseded(msgs, protect_messages=4)
    assert info["stale"] == 1 and out[2]["content"].startswith(STALE_MARK)


def test_lectura_reciente_protegida_no_se_marca_obsoleta():
    msgs = _conv(("read_file", {"path": "a.py"}, BIG), ("edit_file", {"path": "a.py"}, "ok"), tail=0)
    out, info = elide_superseded(msgs, protect_messages=4)
    assert info["elided"] == 0 and out is msgs


def test_tramos_distintos_no_se_sustituyen():
    msgs = _conv(("read_file", {"path": "a.py", "offset": 1, "limit": 40}, BIG), ("read_file", {"path": "a.py", "offset": 41, "limit": 40}, BIG + "x"))
    _, info = elide_superseded(msgs)
    assert info["elided"] == 0


def test_excluidas_y_pequenas_intactas():
    msgs = _conv(("memory_read", {"q": "a"}, BIG), ("memory_read", {"q": "a"}, BIG), ("read_file", {"path": "b"}, "corto"),
                 ("read_file", {"path": "b"}, "corto"))
    _, info = elide_superseded(msgs, exclude=lambda n: n.startswith("memory_"))
    assert info["elided"] == 0


def test_interruptor(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_CTX_SUPERSEDE", "0")
    msgs = _conv(("search_files", {"query": "iva"}, BIG), ("search_files", {"query": "iva"}, BIG))
    assert elide_superseded(msgs)[1]["elided"] == 0


def test_integrado_en_mask_observations():
    msgs = _conv(("read_file", {"path": "a.py"}, BIG * 5), ("read_file", {"path": "a.py"}, BIG * 5 + "v2"), tail=6)
    pol = derive_policy(8192, keep_last=2)
    out, info = mask_observations(msgs, policy=pol, est=lambda t: len(t) // 4)
    assert info["cleared"] >= 1 and info.get("superseded", {}).get("rereads") == 1
    assert out[4]["content"] == BIG * 5 + "v2"                                # la lectura vigente queda literal (keep_last)
