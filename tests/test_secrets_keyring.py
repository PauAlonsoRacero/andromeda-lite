"""F46 — llavero del sistema como almacén preferente, respaldo en archivo y migración verificada."""
import json
import os
import stat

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

    def set_password(self, service, username, password):
        if username in self.fail_set:
            raise RuntimeError("llavero bloqueado")
        self.d[(service, username)] = password

    def get_password(self, service, username):
        return self.d.get((service, username))

    def delete_password(self, service, username):
        self.d.pop((service, username), None)


@pytest.fixture
def kr(monkeypatch):
    previo = keyring.get_keyring()
    mem = MemKeyring()
    keyring.set_keyring(mem)
    monkeypatch.delenv("ANDROMEDA_SECRETS_BACKEND", raising=False)
    monkeypatch.delenv("API_KEY_X", raising=False)
    yield mem
    keyring.set_keyring(previo)
    ss._kr = None


def test_con_llavero_las_claves_no_tocan_el_disco(kr, tmp_path):
    ss.init(tmp_path)
    assert ss.protection()["mode"] == "keyring" and "llavero" in ss.protection()["text"]
    ss.set_key("API_KEY_X", "secreto-123")
    assert ss.get("API_KEY_X") == "secreto-123" and ss.has_key("API_KEY_X")
    assert not (tmp_path / "mcp_secrets.json").exists()
    assert "secreto-123" not in (tmp_path / "mcp_secrets.index.json").read_text()        # el índice sólo guarda nombres
    assert ss.list_configured() == ["API_KEY_X"] and ss.status(["API_KEY_X", "OTRA"]) == {"API_KEY_X": True, "OTRA": False}
    assert ss.delete_key("API_KEY_X") and ss.get("API_KEY_X") is None and ss.list_configured() == []
    assert not ss.delete_key("API_KEY_X")


def test_el_almacen_gana_y_el_entorno_es_el_respaldo(kr, tmp_path, monkeypatch):
    """SEC-03 (Plan Maestro v10): lo que el usuario guarda en Conectores manda; una variable heredada del entorno (p. ej.
    de un .zshrc antiguo) solo se usa si no hay nada guardado. Antes ganaba el entorno y la interfaz no podía corregirla."""
    ss.init(tmp_path)
    ss.set_key("API_KEY_X", "guardada")
    monkeypatch.setenv("API_KEY_X", "del-entorno")
    assert ss.get("API_KEY_X") == "guardada" and ss.resolve_secret("API_KEY_X") == "guardada"
    assert ss.source_of("API_KEY_X") == "store"
    ss.delete_key("API_KEY_X")
    assert ss.get("API_KEY_X") == "del-entorno" and ss.source_of("API_KEY_X") == "env"
    monkeypatch.delenv("API_KEY_X")
    assert ss.get("API_KEY_X") is None and ss.source_of("API_KEY_X") is None


def test_migra_el_archivo_al_llavero_verificando_y_lo_borra(kr, tmp_path):
    (tmp_path / "mcp_secrets.json").write_text(json.dumps({"A": "uno", "B": "dos"}))
    ss.init(tmp_path)
    assert ss.get("A") == "uno" and ss.get("B") == "dos"
    assert not (tmp_path / "mcp_secrets.json").exists()
    assert kr.d[(ss.SERVICE, "A")] == "uno"


def test_si_una_clave_no_se_puede_migrar_se_queda_en_el_archivo_y_se_avisa(kr, tmp_path):
    kr.fail_set.add("B")
    (tmp_path / "mcp_secrets.json").write_text(json.dumps({"A": "uno", "B": "dos"}))
    ss.init(tmp_path)
    assert ss.get("A") == "uno" and ss.get("B") == "dos"                      # nada se pierde
    assert json.loads((tmp_path / "mcp_secrets.json").read_text()) == {"B": "dos"}
    p = ss.protection()
    assert p["mode"] == "mixed" and "1 clave" in p["text"]


def test_si_el_llavero_falla_al_guardar_cae_al_archivo(kr, tmp_path):
    ss.init(tmp_path)
    kr.fail_set.add("K")
    ss.set_key("K", "valor")
    assert ss.get("K") == "valor" and json.loads((tmp_path / "mcp_secrets.json").read_text()) == {"K": "valor"}


def test_sin_llavero_utilizable_usa_archivo_y_lo_dice(tmp_path, monkeypatch):
    from keyring.backends import fail
    previo = keyring.get_keyring()
    keyring.set_keyring(fail.Keyring())
    monkeypatch.delenv("ANDROMEDA_SECRETS_BACKEND", raising=False)
    try:
        ss.init(tmp_path)
        ss.set_key("K", "v")
        p = ss.protection()
        assert p["mode"] == "file" and "permisos del sistema de ficheros" in p["text"] and p["problem"]
        assert ss.get("K") == "v"
        if os.name != "nt":
            assert stat.S_IMODE((tmp_path / "mcp_secrets.json").stat().st_mode) == 0o600
    finally:
        keyring.set_keyring(previo)


def test_se_puede_forzar_el_archivo(kr, tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SECRETS_BACKEND", "file")
    ss.init(tmp_path)
    ss.set_key("K", "v")
    assert ss.protection()["mode"] == "file" and kr.d == {} and (tmp_path / "mcp_secrets.json").exists()


def test_endpoint_de_proteccion(kr, tmp_path):
    from fastapi.testclient import TestClient

    from app import create_app
    ss.init(tmp_path)
    with TestClient(create_app()) as c:
        r = c.get("/api/mcp/keys-protection").json()
        assert r["mode"] in ("keyring", "file", "mixed") and r["text"] and "backend" in r


# ── macOS sin llavero: la comprobación no abre avisos ──
@pytest.fixture
def kr_mac(kr, monkeypatch):
    monkeypatch.setattr(type(kr), "__module__", "keyring.backends.macOS")
    return kr


@pytest.mark.parametrize("estado, modo", [("missing", "file"), ("locked", "keyring"), ("ready", "keyring"), ("unknown", "keyring")])
def test_macos_mira_el_llavero_antes_de_escribir(kr_mac, tmp_path, monkeypatch, estado, modo):
    from app.security import mac_keychain
    escrituras = []
    original = type(kr_mac).set_password
    monkeypatch.setattr(type(kr_mac), "set_password", lambda s, *a: (escrituras.append(a[1]), original(s, *a))[1])
    monkeypatch.setattr(mac_keychain, "state", lambda: estado)
    ss.init(tmp_path)
    assert ss.protection()["mode"] == modo
    assert bool(escrituras) is (estado in ("ready", "unknown"))      # sin llavero o bloqueado, ni una escritura de prueba


def test_macos_la_prueba_se_hace_sin_ventanas(kr_mac, tmp_path, monkeypatch):
    import contextlib

    from app.security import mac_keychain
    dentro = []

    @contextlib.contextmanager
    def silencio():
        dentro.append(True)
        yield
        dentro.pop()
    original = type(kr_mac).set_password

    def guardar(s, *a):
        assert dentro, "escribió en el llavero con las ventanas del sistema permitidas"
        return original(s, *a)
    monkeypatch.setattr(type(kr_mac), "set_password", guardar)
    monkeypatch.setattr(mac_keychain, "state", lambda: "ready")
    monkeypatch.setattr(mac_keychain, "no_prompts", silencio)
    ss.init(tmp_path)
    assert ss.protection()["mode"] == "keyring"
