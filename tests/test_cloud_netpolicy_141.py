"""El cliente cloud (cuentas/licencia) pasa por la política de red: se registra en el panel de egress y se bloquea sin red."""
import httpx
import pytest

from app.cloud import client
from app.core.netpolicy import policy


@pytest.fixture(autouse=True)
def _limpio(tmp_path, monkeypatch):
    monkeypatch.setattr(client, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(client, "_SESSION_FILE", tmp_path / "s.json")
    monkeypatch.setattr(client, "_LICENSE_FILE", tmp_path / "l.jwt")
    policy.clear()
    yield
    policy.set_offline(None)
    policy.clear()


def test_sin_red_bloquea_login_y_no_sale_nada(monkeypatch):
    policy.set_offline(True)
    llamadas = []
    monkeypatch.setattr(httpx.Client, "send", lambda self, req, **k: llamadas.append(req))
    with pytest.raises(client.CloudError, match="Sin red"):
        client.login("a@b.c", "x")
    assert llamadas == []
    assert any(c["purpose"] == "cloud-account" and not c["allowed"] for c in policy.log())


def test_con_red_la_conexion_queda_registrada(monkeypatch):
    policy.set_offline(False)

    def falso(self, req, **k):
        return httpx.Response(401, json={"detail": "mal"}, request=req)
    monkeypatch.setattr(httpx.Client, "send", falso)
    with pytest.raises(client.CloudError):
        client.login("a@b.c", "x")
    assert any(c["purpose"] == "cloud-account" and c["allowed"] for c in policy.log())
