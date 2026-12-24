"""Hallazgo HAR-06: `GET /api/traces/{request_id}` existe, valida el id y no tapa las rutas fijas."""


def test_ruta_existe_y_no_tapa_las_fijas(shared_client):
    r = shared_client.get("/api/traces/no-existe-123")
    assert r.status_code == 404 and r.json()["code"] == "NOT_FOUND"
    assert shared_client.get("/api/traces/export").json().get("sanitized") is True
    assert shared_client.get("/api/traces/metrics").status_code == 200


def test_id_no_valido(shared_client):
    r = shared_client.get("/api/traces/" + "a" * 200)
    assert r.status_code == 422 and r.json()["code"] == "INVALID_ID"
