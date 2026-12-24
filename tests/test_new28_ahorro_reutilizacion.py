"""NEW-28 — Medir el ahorro real de la reutilización.

Aceptación: un informe reproducible indica si un workflow compensa; si el ahorro es negativo, sugiere no promoverlo. Además: coste
por tarea de ejecutar, reflexionar y evaluar frente a ejecuciones sin aprendizaje; usos para amortizar; etiquetas
medido/estimado/desconocido; nada de cifras de terceros.
"""
import json

import pytest

from app.skills import reuse_savings as rs


@pytest.fixture
def datos(tmp_path, monkeypatch):
    d = tmp_path / "datos"
    d.mkdir()
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(d))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_GUARD", "0")
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    return d


S = "workflow:wf-x"


def _base(d, n=3, tokens=1000, ms=900.0, q=None):
    for i in range(n):
        rs.record(d, subject=S, task_id=f"b{i}", mode="baseline", phase="execute", tokens=tokens, ms=ms, quality=q)


def _uso(d, n, tokens=100, ms=300.0, q=None, desde=0):
    for i in range(desde, desde + n):
        rs.record(d, subject=S, task_id=f"u{i}", mode="reuse", phase="execute", tokens=tokens, ms=ms, quality=q)


def test_amortizacion_y_ahorro_neto(datos):
    _base(datos)
    rs.record(datos, subject=S, task_id="aprender", mode="reuse", phase="learn", tokens=4000, ms=50.0)
    rs.record(datos, subject=S, task_id="validar", mode="reuse", phase="evaluate", tokens=500, ms=20.0)
    rs.record(datos, subject=S, task_id="reflexion", mode="reuse", phase="reflect", tokens=0, ms=5.0)
    _uso(datos, 3)
    r = rs.subject_report(datos, S)
    tk = r["metrics"]["tokens"]
    assert tk == {"baseline_per_task": 1000.0, "reuse_per_task": 100.0, "learning_cost": 4500.0, "saving_per_use": 900.0,
                  "net_saving": 3 * 900.0 - 4500.0, "breakeven_uses": 5, "quality": "measured"}
    assert r["recommendation"] == "not_amortized_yet" and r["decided_by"] == "tokens"
    _uso(datos, 3, desde=3)
    r = rs.subject_report(datos, S)
    assert r["metrics"]["tokens"]["net_saving"] == 6 * 900.0 - 4500.0 and r["recommendation"] == "promote"
    assert r["baseline_tasks"] == 3 and r["reuse_tasks"] == 6


def test_ahorro_negativo_sugiere_no_promover(datos):
    _base(datos, tokens=200)
    rs.record(datos, subject=S, task_id="aprender", mode="reuse", phase="learn", tokens=0, ms=1.0)
    _uso(datos, 4, tokens=350)
    r = rs.subject_report(datos, S)
    assert r["metrics"]["tokens"]["saving_per_use"] == -150.0 and r["metrics"]["tokens"]["breakeven_uses"] is None
    assert r["recommendation"] == "do_not_promote"


def test_informe_reproducible(datos):
    _base(datos)
    _uso(datos, 2)
    a, b = rs.report(datos), rs.report(datos)
    assert a == b and a["ledger_digest"] and a["origin"] == "local"
    assert rs.record(datos, subject=S, task_id="u0", mode="reuse", phase="execute", tokens=1, ms=1.0) is None   # idempotente
    assert rs.report(datos) == a
    rs.record(datos, subject=S, task_id="u9", mode="reuse", phase="execute", tokens=100, ms=300.0)
    assert rs.report(datos)["ledger_digest"] != a["ledger_digest"]


def test_etiquetas_medido_estimado_desconocido(datos):
    _base(datos, tokens=rs.estimate_tokens(3200), q={"tokens": "estimated"})
    _uso(datos, 2)
    rs.record(datos, subject=S, task_id="aprender", mode="reuse", phase="learn", tokens=0, ms=10.0)
    r = rs.subject_report(datos, S)
    assert r["metrics"]["tokens"]["baseline_per_task"] == 1000.0 and r["metrics"]["tokens"]["quality"] == "estimated"
    assert r["metrics"]["ms"]["quality"] == "measured" and r["metrics"]["energy_wh"]["quality"] == "unknown"
    assert r["metrics"]["energy_wh"]["saving_per_use"] is None                    # sin dato no hay cifra
    # Una tarea sin tokens conocidos: el ahorro de tokens es desconocido y decide el tiempo medido
    rs.record(datos, subject=S, task_id="u7", mode="reuse", phase="execute", tokens=None, ms=300.0)
    r = rs.subject_report(datos, S)
    assert r["metrics"]["tokens"]["saving_per_use"] is None and r["metrics"]["tokens"]["quality"] == "unknown"
    assert r["decided_by"] == "ms" and r["recommendation"] == "promote"


def test_sin_datos_o_sin_linea_base(datos):
    _uso(datos, 3)
    assert rs.subject_report(datos, S)["recommendation"] == "insufficient_data"
    _base(datos)                                              # ahorra por uso, pero sin registro del coste de aprender
    r = rs.subject_report(datos, S)
    assert r["metrics"]["tokens"]["saving_per_use"] == 900.0 and r["metrics"]["tokens"]["net_saving"] is None
    assert r["metrics"]["tokens"]["quality"] == "unknown" and r["recommendation"] == "insufficient_data"
    assert rs.subject_report(datos, "workflow:nada") is None


def test_no_se_presentan_cifras_de_terceros(datos):
    with pytest.raises(rs.LedgerError):
        rs.record(datos, subject="paper:agentrun", task_id="x", mode="baseline", phase="execute", tokens=1)
    with pytest.raises(rs.LedgerError):
        rs.record(datos, subject=S, task_id="x", mode="otro", phase="execute", tokens=1)
    with pytest.raises(rs.LedgerError):
        rs.record(datos, subject=S, task_id="x", mode="reuse", phase="execute", tokens=-5)
    _base(datos)
    _uso(datos, 2)
    antes = rs.report(datos)
    with open(datos / rs.LEDGER, "a", encoding="utf-8") as f:     # una línea ajena (p. ej. copiada de un artículo) no cuenta
        f.write(json.dumps({"subject": S, "task_id": "u99", "mode": "reuse", "phase": "execute", "tokens": 1, "ms": 1,
                            "quality": {"tokens": "measured", "ms": "measured"}, "origin": "agentrun-paper"}) + "\n")
    assert rs.report(datos) == antes


def test_ruta_http_y_aviso_al_aprobar(datos, tmp_path, monkeypatch):
    """Workflow cuyo uso cuesta MÁS que planificar: al aprobarlo se sugiere no promoverlo (la persona decide)."""
    from fastapi.testclient import TestClient
    from app import create_app
    from app.skills import workflows as wf
    from app.skills.workflow_store import WorkflowStore
    from app.agent.registry import build_registry
    d = {"format": wf.FORMAT, "id": "wf-x", "name": "x", "inputs": {"type": "object", "properties": {}}, "outputs": {},
         "steps": [{"id": "a", "type": "tool", "tool": "list_dir", "args": {}}], "result": {}}
    d["tools"] = wf.freeze_tools(d, build_registry())
    st = WorkflowStore(datos)
    v = st.save(d, origin="editor")
    st.set_validation("wf-x", v["version"], {"ok": True})
    _base(datos, tokens=10, ms=1.0)
    _uso(datos, 2, tokens=500, ms=900.0)
    cl = TestClient(create_app())
    r = cl.post("/api/workflows/wf-x/approve", json={"version": 1})
    assert r.status_code == 200 and r.json()["advice"] == "do_not_promote"
    rep = cl.get("/api/workflows/savings").json()
    assert rep["subjects"][0]["subject"] == S and rep == cl.get("/api/workflows/savings").json()
    assert cl.get("/api/workflows/wf-x").json()["savings"]["recommendation"] == "do_not_promote"
