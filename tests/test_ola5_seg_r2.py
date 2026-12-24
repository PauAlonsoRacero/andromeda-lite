"""Ola 5, ronda 2 (seguridad): comparación de tokens que no revienta con no ASCII."""
import pytest
from fastapi.testclient import TestClient

from app import create_app
from app.core.consteq import eq


def test_eq_no_lanza_y_compara():
    assert eq("abc", "abc") and not eq("abc", "abd")
    assert eq("ñandú", "ñandú") and not eq("ñandú", "nandu")
    assert not eq("x", None) and not eq(None, "x")
    assert eq(b"abc", "abc")


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    with TestClient(create_app()) as c:
        yield c


@pytest.mark.parametrize("cab", ["x-andromeda-token", "authorization"])
def test_token_no_ascii_da_403_no_500(cliente, cab):
    valor = "ñandú-€".encode("latin-1", "replace") if cab == "x-andromeda-token" else b"Bearer \xf1and\xfa"
    h = {cab: valor}
    cliente.headers.pop("x-andromeda-token", None)
    r = cliente.put("/api/auth/profile", headers=h, json={"display_name": "x"})
    assert r.status_code in (401, 403), r.status_code


@pytest.mark.parametrize("host", [
    "169.254.169.254", "2852039166", "0xa9.0xfe.0xa9.0xfe", "0251.0376.0251.0376", "169.254.169.254.nip.io",
    "[64:ff9b::a9fe:a9fe]", "[::ffff:169.254.169.254]", "metadata.google.internal",
])
def test_destinos_de_metadatos_bloqueados_en_todas_sus_formas(host):
    from app.core.netpolicy import _is_metadata
    assert _is_metadata(host), host


@pytest.mark.parametrize("host", ["localhost.", "127.1", "2130706433", "10.0.0.5.nip.io", "192.168.1.1", "[fe80::1]", "0x7f.1"])
def test_privadas_y_loopback_en_formas_raras(host):
    from app.core.netpolicy import _is_private_literal
    assert _is_private_literal(host), host


@pytest.mark.parametrize("host", ["example.com", "8.8.8.8", "1.1.1.1.nip.io", "docs.python.org", "123.example.org"])
def test_publicas_no_se_bloquean(host):
    from app.core.netpolicy import _is_metadata, _is_private_literal
    assert not _is_metadata(host)
    assert not _is_private_literal(host)


def test_audit_chain_sobrevive_a_linea_final_truncada(tmp_path):
    from app.observability.audit_chain import AuditChain
    ch = AuditChain(tmp_path)
    ch.append({"a": 1})
    ch.append({"a": 2})
    with ch.path.open("a", encoding="utf-8") as f:
        f.write('{"n": 3, "ts": 1.0, "ev')            # corte a mitad de escritura, sin salto de línea
    from app.observability import audit_chain as m
    m._TAILS.clear()
    rec = ch.append({"a": 4})                         # no debe lanzar
    assert rec["n"] == 3
    assert ch.verify()["ok"] is False                 # la línea rota sigue señalada
