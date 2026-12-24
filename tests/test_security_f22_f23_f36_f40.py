"""F22 (sandbox en /raw), F23 (filtro de red 172.x), F36 (_safe_path), F40 (descargas)."""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import create_app

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    with TestClient(create_app()) as c:
        c.ws = tmp_path
        yield c


# ── F22 ──────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("nombre", ["a.html", "a.htm", "a.svg", "a.xml"])
def test_raw_activo_lleva_sandbox(client, nombre):
    (client.ws / nombre).write_text("<script>fetch('/api/files/delete')</script>")
    r = client.get("/api/files/raw", params={"path": nombre})
    assert r.status_code == 200
    csp = r.headers.get("content-security-policy", "")
    assert csp.startswith("sandbox"), f"{nombre} sin sandbox: {csp!r}"
    assert "allow-same-origin" not in csp


def test_raw_inerte_no_necesita_sandbox_pero_sigue_funcionando(client):
    (client.ws / "n.txt").write_text("hola")
    r = client.get("/api/files/raw", params={"path": "n.txt"})
    assert r.status_code == 200 and r.text == "hola"


# ── F40 ──────────────────────────────────────────────────────────────────────
def test_descarga_escapa_comillas_y_usa_rfc5987(client):
    nombre = 'a"b ñ.txt'
    (client.ws / nombre).write_text("x")
    r = client.get("/api/files/raw", params={"path": nombre, "download": "1"})
    cd = r.headers["content-disposition"]
    assert 'filename="a"b' not in cd            # comilla sin escapar
    assert "filename*=UTF-8''" in cd
    assert "%C3%B1" in cd                        # la ñ va codificada


# ── F36 ──────────────────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_write_file_fuera_de_la_raiz_da_error(tmp_path, monkeypatch):
    raiz = tmp_path / "ws"
    raiz.mkdir()
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(raiz))
    from app.mcp.builtin_tools import call_builtin
    fuera = str(tmp_path / "otro" / "passwd_x")
    r = await call_builtin("write_file", {"path": fuera, "content": "x"})
    assert r.is_error
    assert "fuera del workspace" in r.error_msg.lower()
    assert not (raiz / "passwd_x").exists()      # ya no se "reancla" en silencio
    assert not (tmp_path / "otro").exists()


@pytest.mark.asyncio
async def test_write_file_con_traversal_da_error(tmp_path, monkeypatch):
    raiz = tmp_path / "ws"
    raiz.mkdir()
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(raiz))
    from app.mcp.builtin_tools import call_builtin
    r = await call_builtin("write_file", {"path": "../escape.txt", "content": "x"})
    assert r.is_error
    assert not (tmp_path / "escape.txt").exists()
    assert not (raiz / "escape.txt").exists()


@pytest.mark.asyncio
async def test_write_file_dentro_sigue_funcionando(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path))
    from app.mcp.builtin_tools import call_builtin
    r = await call_builtin("write_file", {"path": "sub/ok.txt", "content": "hola"})
    assert not r.is_error
    assert (tmp_path / "sub" / "ok.txt").read_text() == "hola"


# ── F23 ──────────────────────────────────────────────────────────────────────
def _con_ip(ip, monkeypatch, **env):
    monkeypatch.delenv("ANDROMEDA_ALLOW_REMOTE", raising=False)
    monkeypatch.delenv("ANDROMEDA_TRUSTED_CIDR", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return TestClient(create_app(), client=(ip, 50000))


def test_ip_172_de_red_local_sin_proxy_confiable_se_rechaza(monkeypatch):
    with _con_ip("172.20.1.5", monkeypatch) as c:
        assert c.get("/api/health").status_code == 403


def test_ip_172_con_cidr_confiable_configurado_pasa(monkeypatch):
    with _con_ip("172.20.1.5", monkeypatch,
                 ANDROMEDA_TRUSTED_CIDR="172.16.0.0/12") as c:
        assert c.get("/api/health").status_code != 403


def test_ip_172_fuera_del_cidr_confiable_se_rechaza(monkeypatch):
    with _con_ip("172.20.1.5", monkeypatch,
                 ANDROMEDA_TRUSTED_CIDR="172.18.0.0/16") as c:
        assert c.get("/api/health").status_code == 403


def test_cidr_invalido_no_abre_la_puerta(monkeypatch):
    with _con_ip("172.20.1.5", monkeypatch, ANDROMEDA_TRUSTED_CIDR="esto-no-es-un-cidr") as c:
        assert c.get("/api/health").status_code == 403


def test_compose_publica_solo_en_loopback_y_declara_cidr():
    texto = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    puertos = re.findall(r'^\s*-\s*"([^"]*:\d+:\d+|\d+:\d+)"', texto, re.M)
    assert puertos, "no se encontraron puertos publicados"
    for p in puertos:
        assert p.startswith("127.0.0.1:"), f"puerto expuesto en todas las interfaces: {p}"
    assert "ANDROMEDA_TRUSTED_CIDR" in texto
