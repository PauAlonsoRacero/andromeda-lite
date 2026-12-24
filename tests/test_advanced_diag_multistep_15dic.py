"""15-dic: batería «Varios pasos y condiciones» del diagnóstico avanzado (se borra con scripts/remove_advanced_diagnostics.py)."""
from __future__ import annotations


def test_bateria_multistep_y_soluciones_correctas():
    from app.advanced_diag import suites as S
    cs = {c["id"]: c for c in S.LLM_SUITES["multistep"]["cases"]}
    assert len(cs) == 20 and all(k in cs for k in ("boxes", "boxes_andromeda", "boxes_think"))
    assert cs["boxes_think"]["think"] is True and cs["boxes_think"]["depth"] == "standard"
    assert "paso a paso" in cs["loan_andromeda"]["system"]
    buenas = {"boxes": "Primera: 20, segunda: 10, tercera: 15.", "loan": "Entrada 3.600 €, intereses 3.456 €, seguro 3.600 €. Total: 25.056 €",
              "schedule": "Solo queda el jueves.", "race": "Orden E, A, C, B, D. Segunda posición: A", "recipe": "Necesito 750 g, me faltan 300 g: 2"}
    malas = {"boxes": "Primera: 18, segunda: 9, tercera: 13.", "loan": "Total: 21.600 €", "schedule": "El martes.",
             "race": "Segunda posición: E", "recipe": "Hacen falta 300 g: 1 paquete"}
    for cid, txt in buenas.items():
        assert cs[cid]["check"](txt, [])[0], cid
        assert not cs[cid]["check"](malas[cid], [])[0], cid


def test_enrutador_del_diagnostico_incluye_varios_pasos():
    from app.advanced_diag import suites as S
    assert "multifactor" in {c["id"] for c in S.LITE_SUITES["a_routing"]["cases"]}


def test_variante_verify_segunda_pasada():
    from app.advanced_diag import suites as S
    from app.core.multistep import verify_messages
    cs = {c["id"]: c for c in S.LLM_SUITES["multistep"]["cases"]}
    assert cs["loan_verify"]["verify"] is True and cs["loan_verify"]["depth"] == "standard"
    m = verify_messages([{"role": "user", "content": "p"}], "r1")
    assert [x["role"] for x in m] == ["user", "assistant", "user"] and m[1]["content"] == "r1" and "corrígelo" in m[2]["content"]


def test_bench_hace_dos_llamadas_en_verify():
    from app.advanced_diag import bench as B
    from app.advanced_diag import suites as S

    class OL:
        def __init__(self):
            self.n = []

        def chat(self, model, messages, **kw):
            self.n.append(messages)
            txt = "creo que 24000" if len(self.n) == 1 else "Revisado: 25056"
            return {"http": 200, "text": txt, "thinking": "", "calls": [], "ttft_ms": 1, "total_ms": 10, "gen_tokens": 5}
    ol = OL()
    b = B.Bench.__new__(B.Bench)
    b._cancel = None
    out = b._llm_trial(ol, "m", "multistep", "loan_verify", 0, set(), {})
    assert len(ol.n) == 2 and out["ok"] is True and out["total_ms"] == 20 and out["gen_tokens"] == 10
    assert any(c["id"] == "loan_verify" for c in S.LLM_SUITES["multistep"]["cases"])
