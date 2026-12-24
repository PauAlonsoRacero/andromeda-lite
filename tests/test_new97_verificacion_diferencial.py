"""NEW-97: verificación diferencial base (git HEAD, solo lectura) vs candidata y detector de tests debilitados.

ACEPTAR: Unicode/escape JSON · CRLF fragmentado · tool calls · cancelación · sin facturación doble (una sola llamada al
modelo) · leak canaries · asserts debilitados detectados y excepción aprobada · fingerprints por configuración/SHA."""
import asyncio
import importlib
import json
from pathlib import Path

import pytest

from app.core import diffverify as dv

RAIZ = Path(__file__).resolve().parents[1]
CANARIO = "CANARIO-7f3a-secreto"


def _l(d):
    return (json.dumps(d, ensure_ascii=True) + "\n").encode()


def _cand():
    return importlib.import_module("app.inference.ollama_http")


def _base():
    src = dv.head_source(RAIZ, "backend/app/providers/ollama_http.py")
    if src is None:
        pytest.skip("sin HEAD de git en este entorno")
    return dv.load_module_from_source(src, "_t_base_ollama_http")


def _rec_rica():
    txt = "héllo   😀 \"comillas\" \\ barra " + CANARIO
    a = json.dumps({"message": {"content": txt}}).encode()          # ensure_ascii: é, 😀 (pares sustitutos)
    tool = _l({"message": {"tool_calls": [{"function": {"name": "send_email", "arguments": {"to": "x@y.z", "body": CANARIO}}}]}})
    done = _l({"done": True, "prompt_eval_count": 11, "eval_count": 7})
    # CRLF partido entre trozos y una línea JSON partida a la mitad
    return dv.Recording([a[:9], a[9:] + b"\r", b"\n" + tool[:20], tool[20:], done], model_calls=1)


def test_replay_unicode_escapes_crlf_fragmentado_y_tool_calls():
    spies = dv.SpyTools()
    r = asyncio.run(dv.replay_ndjson(_cand(), _rec_rica(), spies=spies))
    assert r["error"] is None and r["invalid"] == 0
    assert r["events"][0]["text"].startswith("héllo   😀 \"comillas\" \\ barra")
    assert [e["stage"] for e in r["events"]] == ["content", "tool_call"]
    assert spies.calls and spies.calls[0][0] == "send_email"         # espía: no se ejecuta nada real
    assert r["billing"] == [{"prompt_eval_count": 11, "eval_count": 7}]


def test_diferencial_base_head_vs_candidata_sin_diferencias_y_una_sola_llamada():
    rec = _rec_rica()
    rep = asyncio.run(dv.differential(_base(), _cand(), rec, config="lite-default", sha=dv.head_sha(RAIZ)))
    assert rep["diffs"] == [] and rep["model_calls"] == 1             # una grabación, dos ramas: sin facturación doble
    assert rep["billing_base"] == rep["billing_cand"] and len(rep["billing_cand"]) == 1
    assert rep["sha"] and rep["config"] == "lite-default" and rep["n_fingerprints"] == 2 and rep["stages"] == {"content": 1, "tool_call": 1}


def test_leak_canary_no_sale_en_el_informe():
    rep = asyncio.run(dv.differential(_cand(), _cand(), _rec_rica(), sha="x"))
    txt = json.dumps(rep, ensure_ascii=False)
    assert CANARIO not in txt and "héllo" not in txt and "x@y.z" not in txt
    assert set(rep["fingerprints"][0]) == {"stage", "piece", "offset", "len"}


VIEJO = "        data = json.loads(raw)\n"
MUT = {
    "tools": VIEJO + "        if isinstance(data, dict) and isinstance(data.get('message'), dict):\n"
                     "            data['message'].pop('tool_calls', None)\n",
    "bytes": VIEJO + "        if isinstance(data, dict) and isinstance(data.get('message'), dict) and data['message'].get('content'):\n"
                     "            data['message']['content'] = data['message']['content'].encode('ascii', 'ignore').decode()\n",
}


@pytest.mark.parametrize("tipo", sorted(MUT))
def test_detecta_regresion_real_en_la_candidata(tipo):
    """La herramienta PUEDE fallar: una candidata que pierde tool calls o estropea el Unicode se detecta (sin texto en el diff)."""
    src = Path(_cand().__file__).read_text(encoding="utf-8")
    assert VIEJO in src
    cand = dv.load_module_from_source(src.replace(VIEJO, MUT[tipo], 1), f"_t_cand_mala_{tipo}")
    rep = asyncio.run(dv.differential(_cand(), cand, _rec_rica()))
    assert tipo in {d["kind"] for d in rep["diffs"]}
    assert CANARIO not in json.dumps(rep)


def test_cancelacion_igual_en_ambas_ramas_y_sin_tool_tras_cancelar():
    rep = asyncio.run(dv.differential(_cand(), _cand(), _rec_rica(), cancel_after=1))
    assert rep["diffs"] == [] and rep["tool_calls"] == 0 and rep["stages"] == {"content": 1, "cancelled": 1}
    assert rep["billing_cand"] == []                                  # cancelado antes del `done`


def test_grabar_llama_una_vez_al_modelo():
    n = {"i": 0}

    async def modelo():
        n["i"] += 1
        yield _l({"message": {"content": "a"}})
        yield _l({"done": True, "eval_count": 1})
    rec = asyncio.run(dv.Recording.record(modelo))
    asyncio.run(dv.differential(_cand(), _cand(), rec))
    assert n["i"] == 1 and rec.model_calls == 1
    assert dv.Recording.from_json(rec.to_json()).chunks == rec.chunks


def test_retencion_acotada(tmp_path):
    import os
    for i in range(5):
        p = tmp_path / f"diffverify-{i}.json"
        p.write_text("{}")
        os.utime(p, (i, i))
    gone = dv.prune_reports(tmp_path, keep=2)
    assert len(gone) == 3 and sorted(p.name for p in tmp_path.iterdir()) == ["diffverify-3.json", "diffverify-4.json"]


def test_git_solo_lectura():
    with pytest.raises(ValueError):
        dv._git(RAIZ, "checkout", "HEAD")
    with pytest.raises(ValueError):
        dv._git(RAIZ, "stash")


# ── tests debilitados ────────────────────────────────────────────────────────────────────────────────────────────
BASE = '''
import pytest
def test_a(x):
    assert f(x) == 1
    assert g(x) < 0.5
    with pytest.raises(ValueError):
        h()
def test_b():
    assert v() >= 10
    assert w() == pytest.approx(1.0, rel=1e-6)
def test_c():
    assert 1
def test_d(monkeypatch):
    assert k()
'''
DEBIL = '''
import pytest
def test_a(x):
    assert f(x) == 1
    assert g(x) < 0.9
@pytest.mark.skip(reason="luego")
def test_b():
    assert v() >= 3
    assert w() == pytest.approx(1.0, rel=0.1)
def test_d(monkeypatch):
    monkeypatch.setattr(m, "k", lambda: True)
    assert k()
'''


def test_detector_asserts_skips_mocks_umbrales():
    kinds = {(f["test"], f["kind"]) for f in dv.analyze_test_change(BASE, DEBIL, "tests/x.py")}
    assert ("test_a", "fewer_asserts") in kinds                       # se quitó el pytest.raises
    assert ("test_a", "relaxed_threshold") in kinds                   # < 0.5 → < 0.9
    assert ("test_b", "new_skip") in kinds
    assert ("test_b", "relaxed_threshold") in kinds                   # >= 10 → >= 3
    assert ("test_b", "approx_loosened") in kinds
    assert ("test_c", "removed_test") in kinds
    assert ("test_d", "new_mock") in kinds


def test_detector_no_marca_endurecimientos():
    duro = BASE.replace("< 0.5", "< 0.1").replace(">= 10", ">= 20").replace("assert 1", "assert 1\n    assert 2")
    assert dv.analyze_test_change(BASE, duro) == []


def test_excepcion_aprobada_exige_adr_y_check_contra_head(tmp_path):
    rel = "tests/test_mcp_contrast_20260728.py"
    exc = dv.load_exceptions(RAIZ / "docs" / "dev" / "test-weakening-exceptions.json")
    assert all(e.get("adr") for e in exc)
    res = dv.check_against_head(RAIZ, [rel], exc)
    assert all(x["approved"] for x in res if x["path"] == rel)
    sin_adr = tmp_path / "e.json"
    sin_adr.write_text(json.dumps({"exceptions": [{"path": rel, "test": "*", "kind": "*"}]}))
    assert dv.load_exceptions(sin_adr) == []
