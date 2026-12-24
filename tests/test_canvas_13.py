"""Canvas (1.3): el editor del panel guarda con POST /api/files/write; debe seguir confinado al workspace."""
import logging

logging.disable(logging.CRITICAL)


def test_guardar_desde_el_canvas_no_sale_del_workspace(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    with _client(tmp_path, monkeypatch) as c:
        for ruta in ("../fuera.txt", "/etc/x.txt", "a/../../b.txt", "..\\fuera.txt"):
            r = c.post("/api/files/write", json={"path": ruta, "content": "x"})
            assert r.status_code == 400, (ruta, r.status_code)
        assert c.post("/api/files/write", json={"path": "nota.md", "content": "uno"}).status_code == 200
        assert c.post("/api/files/write", json={"path": "nota.md", "content": "dos"}).status_code == 200      # sobrescribir = guardar
        assert c.get("/api/files/read", params={"path": "nota.md"}).json()["content"] == "dos"
