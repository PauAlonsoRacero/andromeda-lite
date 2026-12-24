"""SEC-09 (Plan Maestro v10, G-024/G-068): un canario enviado por claves de MCP, login, formulario y consulta no aparece en
ningún destino del diagnóstico (memoria, JSONL, texto del informe). Se prueba con el contenido ACTIVADO (peor caso)."""
from pathlib import Path

import pytest

CANARIO = "CANARIO-sec09-5d1e7b"


@pytest.fixture
def diag_activo(tmp_path, monkeypatch):
    from app.observability import diagnostics as d
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from app.mcp import secrets_store
    monkeypatch.setattr(secrets_store, "_probe_keyring", lambda: None)   # modo archivo en tmp: nunca el llavero real
    monkeypatch.setattr(secrets_store, "_kr", None)
    secrets_store.init(tmp_path)
    previo, contenido = d.is_enabled(), d.content_logging_enabled()
    d.clear(); d.set_enabled(True); d.set_content_logging(True)
    yield d
    from app.mcp import secrets_store
    try:
        secrets_store.delete_key("OBSIDIAN_API_KEY")
    except Exception:                                            # noqa: BLE001
        pass
    d.set_enabled(previo); d.set_content_logging(contenido); d.clear()
    secrets_store._path = None


@pytest.mark.asyncio
async def test_canario_ausente_en_todos_los_destinos(app_client, diag_activo, tmp_path):
    from app.core import support_report
    assert (await app_client.put("/api/mcp/keys/OBSIDIAN_API_KEY", json={"value": CANARIO})).status_code == 200
    await app_client.post("/api/auth/login", json={"username": "nadie", "password": CANARIO})
    await app_client.post("/api/sec09-inexistente", content=f"username=a&password={CANARIO}",
                          headers={"content-type": "application/x-www-form-urlencoded"})
    await app_client.post(f"/api/sec09-inexistente?token={CANARIO}&x=1", json={})
    eventos = diag_activo.get_events()
    assert any(e["category"] == "http" for e in eventos), "el diagnóstico no registró nada: la prueba no probaría nada"
    assert CANARIO not in repr(eventos)
    jsonl = Path(diag_activo.file_path())
    assert jsonl.exists() and CANARIO not in jsonl.read_text(encoding="utf-8")
    assert CANARIO not in support_report.sanitize(diag_activo.as_text())


def test_rutas_de_credenciales_nunca_registran_el_cuerpo():
    from app.observability.tracing import _clip_body
    for ruta in ("/api/mcp/keys", "/api/auth/login", "/api/auth/register", "/api/cloud/login"):
        assert _clip_body(b'{"anything": "x"}', "application/json", ruta).startswith("<cuerpo omitido")


@pytest.mark.asyncio
async def test_canario_ausente_en_las_exportaciones(app_client, diag_activo):
    """SEC-09: también las salidas que el usuario se lleva (registro en texto e informe de soporte)."""
    r = await app_client.put("/api/mcp/keys/OBSIDIAN_API_KEY", json={"value": CANARIO})
    assert r.status_code == 200, r.text
    from app.mcp import secrets_store
    assert secrets_store.resolve_secret("OBSIDIAN_API_KEY") == CANARIO          # lo que hace el conector al conectar
    await app_client.post(f"/api/sec09-inexistente?token={CANARIO}", json={"password": CANARIO})
    diag_activo.log("mcp", "error de conexión", detail=f"401 con clave {CANARIO}")   # un error que la repite
    texto = (await app_client.get("/api/diagnostics/export")).text
    assert "error de conexión" in texto and CANARIO not in texto
    r = await app_client.post("/api/support/export", json={})
    if r.status_code == 200:
        assert CANARIO.encode() not in r.content


def test_n06_el_contenido_caduca_solo(monkeypatch):
    from app.observability import diagnostics as d
    previo = d.content_logging_enabled()
    t0 = 1_000_000.0
    monkeypatch.setattr(d.time, "time", lambda: t0)
    d.set_content_logging(True, ttl_s=60)
    assert d.content_logging_enabled() and d.content_logging_until() == t0 + 60
    monkeypatch.setattr(d.time, "time", lambda: t0 + 61)
    assert not d.content_logging_enabled() and d.content_logging_until() is None
    d.set_content_logging(previo)


def test_n06_por_defecto_metadatos_si_contenido_no():
    import os
    import subprocess
    import sys
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANDROMEDA_DIAG")}
    out = subprocess.run([sys.executable, "-c", "from app.observability import diagnostics as d;"
                          "print(d.is_enabled(), d.content_logging_enabled())"],
                         env={**env, "PYTHONPATH": "backend"}, capture_output=True, text=True, check=True)
    assert out.stdout.split() == ["True", "False"]


def test_n06_retencion_borra_solo_los_viejos(tmp_path, monkeypatch):
    import os
    from app.observability import diagnostics as d
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    logs = tmp_path / "logs"
    logs.mkdir()
    viejo, nuevo = logs / "diagnostics.1.jsonl", logs / "diagnostics.jsonl"
    viejo.write_text("{}\n"); nuevo.write_text("{}\n")
    hace_20_dias = viejo.stat().st_mtime - 20 * 86400
    os.utime(viejo, (hace_20_dias, hace_20_dias))
    assert d.purge_old_files() == 1 and not viejo.exists() and nuevo.exists()


@pytest.mark.asyncio
async def test_n06_el_panel_recibe_hasta_cuando(app_client):
    from app.observability import diagnostics as d
    previo = d.content_logging_enabled()
    await app_client.put("/api/diagnostics", json={"enabled": True, "content": True})
    st = (await app_client.get("/api/diagnostics")).json()
    assert st["content_logging"] is True and st["content_until"] > 0
    d.set_content_logging(previo)
