"""Auditoría de seguridad 28-nov: regresiones de los hallazgos confirmados (cada test falla sin su parche)."""
from __future__ import annotations

import pytest

from app.core import daily_report as dr


def test_feed_doctype_tras_relleno_se_rechaza():
    """SA-01: la comprobación de DOCTYPE/ENTITY solo miraba los primeros 2/4 KB; un comentario de relleno la saltaba y la DTD
    interna se procesaba (entidades definidas por el feed inyectadas en el título)."""
    relleno = b"<!--" + b"a" * 5000 + b"-->"
    body = (b'<?xml version="1.0"?>' + relleno +
            b'<!DOCTYPE rss [<!ENTITY x "INYECTADO">]><rss><channel><item><title>&x;</title>'
            b'<link>https://e.test/a</link></item></channel></rss>')
    with pytest.raises(ValueError):
        dr.parse_feed(body)


def test_feed_normal_sigue_funcionando():
    body = (b'<?xml version="1.0"?><!--' + b"a" * 5000 + b'--><rss><channel><item><title>Hola</title>'
            b'<link>https://e.test/a</link></item></channel></rss>')
    assert dr.parse_feed(body)[0]["title"] == "Hola"


@pytest.fixture
def gate(tmp_path, monkeypatch):
    """Modo servidor: inicio de sesión obligatorio (ANDROMEDA_AUTH_REQUIRED=1). El token de sesión de la interfaz lo recibe
    cualquiera que cargue la página, así que NO es una credencial: la cuenta local es la única barrera."""
    from fastapi.testclient import TestClient

    from app import create_app
    from app.routes import cloud_routes
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANDROMEDA_AUTH_REQUIRED", "1")
    llamadas = []
    monkeypatch.setattr(cloud_routes.cloud, "export_data", lambda: llamadas.append("export") or {"datos": "del dueño"})
    monkeypatch.setattr(cloud_routes.cloud, "delete_account", lambda: llamadas.append("delete") or True)
    monkeypatch.setattr(cloud_routes.cloud, "logout", lambda: llamadas.append("logout"))
    monkeypatch.setattr(cloud_routes.cloud, "start_checkout", lambda: llamadas.append("upgrade") or "https://pago.test")
    monkeypatch.setattr(cloud_routes.cloud, "refresh_profile", lambda: llamadas.append("refresh") or None)
    with TestClient(create_app()) as c:
        yield c, llamadas


def test_cloud_sin_sesion_no_exporta_ni_borra_la_cuenta(gate):
    """SA-02: AuthGateMiddleware eximía TODO /api/cloud/. Con el gate activo, alguien sin sesión local podía exportar los datos
    de la cuenta cloud guardada en la máquina o BORRARLA (y cerrar sesión, iniciar un pago, refrescar)."""
    c, llamadas = gate
    assert c.get("/api/cloud/export", params={"confirm": "EXPORT"}).status_code == 401
    assert c.request("DELETE", "/api/cloud/account", json={"confirm": "DELETE"}).status_code == 401
    for ruta in ("/api/cloud/logout", "/api/cloud/upgrade", "/api/cloud/refresh"):
        assert c.post(ruta).status_code == 401, ruta
    assert llamadas == []


def test_gate_deja_abierto_solo_lo_previo_al_inicio_de_sesion(gate):
    c, llamadas = gate
    assert c.get("/api/cloud/status").status_code == 401          # tampoco revela la cuenta cloud de la máquina
    assert c.post("/api/cloud/login", json={"email": "x@e.test", "password": "p"}).status_code == 401
    assert c.get("/api/health").status_code != 401
    assert c.get("/api/auth/status").status_code == 200
    assert llamadas == []


def test_cloud_con_sesion_local_funciona(gate):
    c, llamadas = gate
    tok = c.post("/api/auth/register", json={"username": "pau", "password": "clave-larga-1"}).json()["token"]
    r = c.get("/api/cloud/export", params={"confirm": "EXPORT"}, headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200 and llamadas == ["export"]


@pytest.mark.parametrize("nombre", ["enlace.fileloc", "enlace.inetloc", "web.webloc", "script.tool", "app.appref-ms",
                                    "ajustes.settingcontent-ms", "consola.msc", "ayuda.chm", "disco.iso", "disco.img", "disco.vhd",
                                    "addin.xll", "inst.application", "perfil.mobileconfig", "lanzar.jnlp", "inst.appinstaller"])
def test_open_in_bloquea_mas_tipos_que_ejecutan(tmp_path, nombre):
    """SA-03: «Abrir» (default) delega en el SO; estos tipos ejecutan o abren otro archivo/URL (un .fileloc apunta a un ejecutable
    de la carpeta y lo lanza; .tool lo ejecuta Terminal; .appref-ms/.settingcontent-ms/.msc/.chm ejecutan en Windows; .iso/.img/.vhd
    montan sin la marca de la web). Antes pasaban el filtro DBG-024."""
    from app.routes.files import open_blocked
    f = tmp_path / nombre
    f.write_text("x", encoding="utf-8")
    assert open_blocked(f)


@pytest.mark.parametrize("nombre", ["nota.md", "foto.png", "informe.pdf", "tabla.xlsx", "datos.csv"])   # ola 6 (4-dic): pagina.html pasa a bloquearse (ver test_ola6_seguridad_puntual)
def test_open_in_tipos_normales_siguen_abriendo(tmp_path, nombre):
    from app.routes.files import open_blocked
    f = tmp_path / nombre
    f.write_text("x", encoding="utf-8")
    assert not open_blocked(f)


def test_local_provider_no_hereda_secretos_del_entorno(monkeypatch, tmp_path):
    import sys
    from app.code.env_provider import Lease, LocalProvider
    monkeypatch.setenv("ANDROMEDA_SECRETO_PRUEBA", "no-debe-verse")
    lease = Lease(id="t", provider="local", cwd=str(tmp_path))
    r = LocalProvider().run(lease, [sys.executable, "-c",
                                    "import os;print(os.environ.get('ANDROMEDA_SECRETO_PRUEBA','ausente'))"], 20)
    assert "no-debe-verse" not in r["output"] and "ausente" in r["output"]


def test_bwrap_ve_el_interprete_fuera_de_usr_sin_montar_home(monkeypatch, tmp_path):
    """Linux con Python de uv/pyenv en HOME: bwrap debe montar SOLO el intérprete (lectura) y recrear sus alias."""
    import os
    import sys
    from pathlib import Path
    from app.agent import sandbox
    casa = tmp_path / "casa"
    real = casa / ".local/share/uv/python/cpython-3.13.9"
    (real / "bin").mkdir(parents=True)
    (real / "bin/python3.13").write_text("")
    alias = casa / ".local/share/uv/python/cpython-3.13"
    os.symlink(real, alias)
    venv = casa / "venv"
    (venv / "bin").mkdir(parents=True)
    os.symlink(alias / "bin/python3.13", venv / "bin/python")
    (casa / ".ssh").mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: casa))
    monkeypatch.setattr(sys, "prefix", str(venv))
    monkeypatch.setattr(sys, "base_prefix", str(alias))
    monkeypatch.setattr(sys, "executable", str(venv / "bin/python"))
    prefs = sandbox._interpreter_prefixes()
    assert prefs == [str(venv.resolve()), str(real.resolve())]
    assert str(casa.resolve()) not in prefs
    assert (str(alias), str(real)) in sandbox._interpreter_links(prefs)
    a = sandbox._bwrap_args(tmp_path, False)
    assert ["--ro-bind", str(real.resolve()), str(real.resolve())] == a[a.index(str(real.resolve())) - 1:][:3]
    # un prefijo que fuese HOME entero nunca se monta
    monkeypatch.setattr(sys, "prefix", str(casa))
    monkeypatch.setattr(sys, "base_prefix", str(casa))
    assert sandbox._interpreter_prefixes() == []
