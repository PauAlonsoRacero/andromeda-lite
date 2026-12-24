"""Lote TELEMETRÍA · eval/diagnostico_app.py: latencia de las rutas GET seguras, Prueba (selftest) existente y recursos, sin red ni Ollama.

La app se arranca EN PROCESO con una carpeta de datos temporal (nunca los datos reales); el arranque real con uvicorn (qa08) no se
prueba aquí (ya lo cubren las pruebas de qa08)."""
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from eval import diagnostico_app as da  # noqa: E402


def test_rutas_seguras_excluye_parametros_efectos_y_las_del_barrido_del_selftest():
    api = {"paths": {"/api/health": {"get": {}}, "/api/chats/{cid}": {"get": {}}, "/api/x": {"post": {}}, "/api/diagnostics/selftest": {"get": {}},
                     "/api/system/shutdown": {"get": {}}, "/api/models/pull": {"get": {}}, "/api/updates/check": {"get": {}}, "/api/chats": {"get": {}}}}
    assert da.rutas_seguras(api) == ["/api/chats", "/api/health"]


def test_medir_rutas_percentiles_y_error_sin_parar():
    tiempos = iter([0, 0, 0, 0])

    def get(r):
        if r == "/rota":
            raise RuntimeError("caída")
        next(tiempos, None)
        return 200, 10
    out = da.medir_rutas(get, ["/a", "/rota", "/b"], reps=3, log=lambda *_: None)
    assert out["/a"]["http"] == 200 and out["/a"]["p50_ms"] is not None and out["/a"]["p95_ms"] >= out["/a"]["p50_ms"]
    assert out["/rota"]["error"].startswith("RuntimeError") and out["/b"]["bytes"] == 10
    r = da.resumen({"rutas": {**out, "/c": {"http": 503, "p95_ms": 1.0}, "/d": {"http": 500, "p95_ms": 2.0}, "/e": {"http": 422}}})
    assert r["rutas_503"] == ["/c"] and r["rutas_5xx"] == ["/d"] and r["rutas_error"] == ["/rota"] and r["rutas_4xx"] == {"/e": 422}


def test_correr_selftest_espera_y_recoge_informe():
    estados = iter([{"status": "running"}, {"status": "done", "counts": {"ok": 3}, "done": 3}])
    r = da.correr_selftest(lambda p, b: object(), lambda p: {"pasos": [1]} if "report" in p else next(estados),
                           lambda p: "# Informe de la Prueba", "rapida", timeout_s=30)
    assert r["estado"] == "done" and r["md"].startswith("# Informe") and r["json"] == {"pasos": [1]} and r["resumen"]["counts"] == {"ok": 3}


def test_diagnostico_en_proceso_completo_con_datos_temporales(tmp_path, monkeypatch):
    import os
    # El diagnóstico cambia estas variables: se restauran. `delenv` de una que no existe no apunta nada, por eso primero se fija.
    for k in ("ANDROMEDA_DATA_DIR", "ANDROMEDA_SESSION_TOKEN", "ANDROMEDA_SECRETS_BACKEND", "ANDROMEDA_WORKSPACE", "ANDROMEDA_ALLOWED_HOSTS"):
        antes = os.environ.get(k)
        monkeypatch.setenv(k, antes or "")
        if antes is None or k in ("ANDROMEDA_WORKSPACE", "ANDROMEDA_ALLOWED_HOSTS"):
            monkeypatch.delenv(k)
    inf = da.diagnosticar(reps=1, selftest="rapida", arranque=False, powermetrics="no", log=lambda *_: None)
    r = inf["resumen"]
    assert r["rutas"] > 50 and r["rutas_2xx"] > 0.8 * r["rutas"] and not r["rutas_5xx"] and not r["rutas_error"]
    assert inf["selftest"]["estado"] == "done" and "# Informe de la Prueba" in inf["selftest"]["md"]
    assert inf["arranque_en_proceso"]["lifespan_s"] is not None and inf["recursos_total"]["n_muestras"] >= 1
    assert inf["fuentes"]["powermetrics"].startswith(("desactivado", "no disponible"))
    rutas = da.guardar(inf, tmp_path)
    md = rutas[0].read_text(encoding="utf-8")
    assert "## Rutas GET seguras" in md and "## Prueba (selftest)" in md and "## Recursos del equipo" in md
    assert json.loads(rutas[1].read_text(encoding="utf-8"))["resumen"]["rutas"] == r["rutas"]
    assert any(p.name.endswith("-selftest.md") for p in rutas)
