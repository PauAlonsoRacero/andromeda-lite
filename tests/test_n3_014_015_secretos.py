"""N3-014/N3-015 — clave vieja no gana tras fallback; borrado de llavero sin éxito falso (fake keyring + reinicio)."""
import json

import keyring
import pytest
from keyring.backend import KeyringBackend

from app.mcp import secrets_store as ss


class MemKeyring(KeyringBackend):
    priority = 5

    def __init__(self):
        super().__init__()
        self.d = {}
        self.fail_set = set()
        self.fail_del = set()
        self.silent_del = set()    # delete «funciona» pero no borra

    def set_password(self, service, username, password):
        if username in self.fail_set:
            raise RuntimeError("bloqueado")
        self.d[(service, username)] = password

    def get_password(self, service, username):
        return self.d.get((service, username))

    def delete_password(self, service, username):
        if username in self.fail_del:
            raise RuntimeError("bloqueado")
        if username in self.silent_del:
            return
        self.d.pop((service, username), None)


@pytest.fixture
def kr(monkeypatch):
    previo = keyring.get_keyring()
    mem = MemKeyring()
    keyring.set_keyring(mem)
    monkeypatch.delenv("ANDROMEDA_SECRETS_BACKEND", raising=False)
    monkeypatch.delenv("K_A", raising=False)
    yield mem
    keyring.set_keyring(previo)
    ss._kr = None


def test_n3_014_fallo_set_con_vieja_en_llavero_gana_la_nueva(kr, tmp_path):
    ss.init(tmp_path)
    ss.set_key("K_A", "vieja")
    kr.fail_set.add("K_A")
    ss.set_key("K_A", "nueva")
    assert ss.get("K_A") == "nueva"
    assert (ss.SERVICE, "K_A") not in kr.d
    ss.init(tmp_path)                                   # «reinicio»: sigue ganando la nueva
    assert ss.get("K_A") == "nueva"


def test_n3_014_si_no_se_puede_retirar_la_vieja_error_honesto_sin_cambio(kr, tmp_path):
    ss.init(tmp_path)
    ss.set_key("K_A", "vieja")
    kr.fail_set.add("K_A")
    kr.fail_del.add("K_A")
    with pytest.raises(RuntimeError):
        ss.set_key("K_A", "nueva")
    assert ss.get("K_A") == "vieja"
    assert not (tmp_path / "mcp_secrets.json").exists()


def test_n3_015_borrado_fallido_no_es_deleted_y_se_reintenta(kr, tmp_path):
    ss.init(tmp_path)
    ss.set_key("K_A", "v")
    kr.fail_del.add("K_A")
    with pytest.raises(ss.SecretDeletePending):
        ss.delete_key("K_A")
    assert (ss.SERVICE, "K_A") in kr.d                      # sigue en el llavero
    assert ss.get("K_A") is None and "K_A" not in ss.list_configured()
    assert json.loads((tmp_path / "mcp_secrets.pending-delete.json").read_text()) == ["K_A"]
    assert "v" not in (tmp_path / "mcp_secrets.pending-delete.json").read_text()
    kr.fail_del.clear()
    ss.init(tmp_path)                                       # reinicio reintenta
    assert (ss.SERVICE, "K_A") not in kr.d
    assert not (tmp_path / "mcp_secrets.pending-delete.json").exists()
    assert ss.list_configured() == []


def test_n3_015_delete_silencioso_que_no_borra_queda_pendiente(kr, tmp_path):
    ss.init(tmp_path)
    ss.set_key("K_A", "v")
    kr.silent_del.add("K_A")
    with pytest.raises(ss.SecretDeletePending):
        ss.delete_key("K_A")
    kr.silent_del.clear()
    assert ss.delete_key("K_A") is True
    assert (ss.SERVICE, "K_A") not in kr.d


def test_n3_015_ruta_devuelve_409_pending(kr, tmp_path):
    import asyncio

    from app.routes import mcp as r
    ss.init(tmp_path)
    ss.set_key("K_A", "v")
    kr.fail_del.add("K_A")
    resp = asyncio.run(r.delete_key("K_A"))
    body = json.loads(resp.body)
    assert resp.status_code == 409 and body["deleted"] is False and body["pending"] is True
