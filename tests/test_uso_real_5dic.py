"""Caja negra del uso real: agrega por modelo desde agent_spans.db, solo lectura y sin contenido."""
import json
import time

from fastapi.testclient import TestClient

from app.metrics import uso_real as UR
from app.metrics.agent_spans import AgentSpanStore


def _llm(ms=1000, tin=500, tout=50, ok=True):
    return {"kind": "llm", "name": "m", "start_ms": 0, "ms": ms, "ok": ok, "tokens_in": tin, "tokens_out": tout}


def _tool(name, ok=True, denied=False):
    return {"kind": "tool", "name": name, "start_ms": 0, "ms": 10, "ok": ok, "denied": denied}


def _base(tmp_path, modelo="gemma4:12b", turnos=12, fallos=0, denegadas=0):
    st = AgentSpanStore(tmp_path / "agent_spans.db")
    for i in range(turnos):
        spans = [_llm(), _tool("read_file", ok=i >= fallos), _tool("write_file", denied=i < denegadas), _llm(ms=500, tout=100)]
        st.save(model=modelo, rounds=2, spans=spans, total_ms=3000 + 100 * i, cancelled=(i == 0))
    return tmp_path / "agent_spans.db"


def test_sin_base_o_vacia_no_crea_nada(tmp_path):
    r = UR.resumen(tmp_path / "no-existe.db")
    assert r["turnos"] == 0 and r["modelos"] == {}
    assert not (tmp_path / "no-existe.db").exists()          # solo lectura: no crea la base
    assert "Sin turnos" in UR.tabla_md(r)


def test_agregado_por_modelo(tmp_path):
    db = _base(tmp_path, fallos=3, denegadas=2)
    m = UR.resumen(db, 0)["modelos"]["gemma4:12b"]
    assert m["turnos"] == 12 and m["cancelados"] == 1 and m["rondas_media"] == 2
    assert m["llamadas_herramienta"] == 24 and m["herr_fallidas"] == 3 and m["herr_denegadas"] == 2
    assert m["herr_fallidas_pct"] == round(3 / 22, 3)         # las denegadas no cuentan como fallo
    assert m["herr_con_fallos"] == {"read_file": 3}
    assert m["tok_s_gen"] == round(12 * 150 / (12 * 1.5), 1)  # 100 tok/s: tokens de salida / tiempo de generación
    assert m["pared_s_p50"] and m["pared_s_p95"] >= m["pared_s_p50"]


def test_filtra_por_modelo_y_fecha(tmp_path):
    db = _base(tmp_path)
    AgentSpanStore(db).save(model="otro", rounds=1, spans=[_llm()], total_ms=1000)
    assert set(UR.resumen(db, 0)["modelos"]) == {"gemma4:12b", "otro"}
    assert set(UR.resumen(db, 0, "otro")["modelos"]) == {"otro"}
    assert UR.resumen(db, time.time() + 60)["turnos"] == 0


def test_hallazgos_y_contraste_con_nativo(tmp_path):
    db = _base(tmp_path, turnos=12, fallos=12)                # 12 de 24 llamadas fallan = 50 %
    res = UR.resumen(db, 0)
    h = UR.hallazgos(res)
    assert h and h[0]["sev"] == "media" and "50%" in h[0]["hallazgo"]
    hn = UR.hallazgos(res, {"gemma4:12b"})
    assert hn[0]["sev"] == "alta" and "nativo en la auditoría" in hn[0]["hallazgo"]
    assert "★" in UR.tabla_md(res, {"gemma4:12b"})


def test_pocas_muestras_no_dan_hallazgos(tmp_path):
    res = UR.resumen(_base(tmp_path, turnos=3, fallos=3), 0)  # 6 llamadas y 3 turnos: por debajo de los mínimos
    assert UR.hallazgos(res) == []


def test_no_hay_contenido_en_la_base(tmp_path):
    db = _base(tmp_path)
    import sqlite3
    c = sqlite3.connect(db)
    cols = {r[1] for t in ("agent_runs", "agent_spans") for r in c.execute(f"PRAGMA table_info({t})")}
    c.close()
    assert not cols & {"content", "args", "arguments", "result", "prompt", "text", "path"}


def test_ruta_real_use(tmp_path, monkeypatch):
    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANDROMEDA_SESSION_TOKEN", "t")
    _base(tmp_path, fallos=12)
    (tmp_path / "model_profiles.json").write_text(json.dumps({}), "utf-8")
    with TestClient(create_app(), base_url="http://127.0.0.1", client=("127.0.0.1", 5)) as c:
        r = c.get("/api/metrics/agent/real-use?range=7d", headers={"X-Andromeda-Session": "t"})
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["modelos"]["gemma4:12b"]["turnos"] == 12 and j["hallazgos"]
        assert c.get("/api/metrics/agent/real-use?range=9y", headers={"X-Andromeda-Session": "t"}).status_code == 422


def test_cli_json(tmp_path, capsys):
    from eval import uso_real as CLI
    _base(tmp_path)
    assert CLI.main(["--datos", str(tmp_path), "--dias", "1", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["turnos"] == 12
