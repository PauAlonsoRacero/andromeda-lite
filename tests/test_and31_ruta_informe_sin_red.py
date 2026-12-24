"""AND-31: la ruta de solo lectura del informe «Sin red» devuelve el informe de core/offline_diag."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes import network


def test_ruta_offline_report_devuelve_las_claves_del_informe():
    app = FastAPI()
    app.include_router(network.router)
    r = TestClient(app).get("/api/network/offline-report")
    assert r.status_code == 200
    d = r.json()
    assert set(d) == {"offline", "unavailable", "still_works", "blocked_attempts"}
    assert isinstance(d["still_works"], list) and d["still_works"]
