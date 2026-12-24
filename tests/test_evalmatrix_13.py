"""MLOps fase 5 — matriz de evaluación: casos × ejecuciones y regresiones."""
import pytest
from fastapi.testclient import TestClient

from app import create_app
from app.metrics.evalmatrix import PASS_AT, EvalError, EvalStore


def informe(model, notas, judge="juez"):
    return {"model": model, "judge": judge, "results": [
        {"id": cid, "category": cid.split("-")[0], "score": s, "latency_ms": 100 + i, "reason": "texto que NO debe guardarse"}
        for i, (cid, s) in enumerate(notas.items())]}


@pytest.fixture
def st(tmp_path):
    return EvalStore(tmp_path / "e.db")


def test_vacio(st):
    assert st.matrix() == {"runs": [], "cases": [], "regressions": [], "pass_at": PASS_AT}


def test_matriz_estados_y_regresion(st):
    st.add(informe("m1", {"fact-1": 5, "fact-2": 4, "razon-1": 2, "razon-2": 0}), label="base", ts=1)
    st.add(informe("m1", {"fact-1": 5, "fact-2": 2, "razon-1": 5, "razon-2": 4}), label="prompt v2", ts=2)
    m = st.matrix()
    assert [r["label"] for r in m["runs"]] == ["base", "prompt v2"]
    rows = {c["id"]: [x and x["status"] for x in c["row"]] for c in m["cases"]}
    assert rows == {"fact-1": ["pass", "pass"], "fact-2": ["pass", "fail"], "razon-1": ["fail", "pass"], "razon-2": ["unjudged", "pass"]}
    assert m["regressions"] == [{"case": "fact-2", "run_id": m["runs"][1]["id"]}]
    # tasa de aciertos solo sobre lo juzgado; lo no juzgado va aparte
    assert (m["runs"][0]["pass"], m["runs"][0]["fail"], m["runs"][0]["unjudged"], m["runs"][0]["pass_rate"]) == (2, 1, 1, 66.7)
    assert m["runs"][1]["pass_rate"] == 75.0
    fila = next(c for c in m["cases"] if c["id"] == "fact-2")["row"]
    assert fila[1]["regression"] and not fila[0]["regression"]


def test_un_caso_sin_juzgar_no_cuenta_como_regresion(st):
    st.add(informe("m", {"a-1": 5}), ts=1)
    st.add(informe("m", {"a-1": 0}), ts=2)         # el juez falló: ni acierto ni fallo
    st.add(informe("m", {"a-1": 2}), ts=3)         # pasaba antes del hueco → regresión respecto a la última nota real
    m = st.matrix()
    assert [x["status"] for x in m["cases"][0]["row"]] == ["pass", "unjudged", "fail"]
    assert [r["run_id"] for r in m["regressions"]] == [m["runs"][2]["id"]]


def test_caso_nuevo_en_una_ejecucion_deja_hueco(st):
    st.add(informe("m", {"a-1": 5}), ts=1)
    st.add(informe("m", {"a-1": 5, "b-1": 1}), ts=2)
    m = st.matrix()
    b = next(c for c in m["cases"] if c["id"] == "b-1")
    assert b["row"][0] is None and b["row"][1]["status"] == "fail" and not m["regressions"]


def test_no_se_guarda_el_texto_del_informe(st, tmp_path):
    st.add(informe("m", {"a-1": 5}))
    assert b"NO debe guardarse" not in (tmp_path / "e.db").read_bytes()
    assert "reason" not in str(st.matrix())


@pytest.mark.parametrize("rep,frag", [
    ({}, "results"), ({"results": []}, "entre 1 y"), ({"results": [{"id": "../x", "score": 3}]}, "id"),
    ({"results": [{"id": "a", "score": 9}]}, "entre 0 y 5"), ({"results": [{"id": "a", "score": "x"}]}, "numérica"),
    ({"results": [{"id": "a", "score": 1}, {"id": "a", "score": 2}]}, "repetido"), ("no", "results"),
])
def test_informes_invalidos(st, rep, frag):
    with pytest.raises(EvalError, match=frag):
        st.add(rep)


def test_solo_se_conservan_las_ultimas_ejecuciones(st, monkeypatch):
    import app.metrics.evalmatrix as em
    monkeypatch.setattr(em, "MAX_RUNS", 3)
    for i in range(5):
        st.add(informe("m", {"a-1": 5}), label=f"r{i}", ts=i)
    assert [r["label"] for r in st.matrix(12)["runs"]] == ["r2", "r3", "r4"]


def test_rutas_api(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    with TestClient(create_app()) as c:
        assert c.get("/api/metrics/eval").json()["runs"] == []
        r = c.post("/api/metrics/eval/import", json={"report": informe("m", {"a-1": 5}), "label": "x"})
        assert r.status_code == 200
        rid = r.json()["id"]
        assert c.post("/api/metrics/eval/import", json={"report": {"results": []}}).status_code == 422
        assert c.get("/api/metrics/eval").json()["runs"][0]["label"] == "x"
        assert c.get("/api/metrics/eval?last=0").status_code == 422
        assert c.delete(f"/api/metrics/eval/{rid}").status_code == 200
        assert c.delete(f"/api/metrics/eval/{rid}").status_code == 404
