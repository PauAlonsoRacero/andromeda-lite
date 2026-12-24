"""E3 — «Crear informe para soporte» (§4.16-6): vista previa y .zip saneado, sin contenido del usuario."""
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from app import create_app
    with TestClient(create_app()) as c:
        yield c


def test_sanear_rutas_y_secretos():
    from app.core.support_report import sanitize
    home = "/home/pau"
    assert sanitize("fallo en /home/pau/proyectos/x.py", home=home) == "fallo en ~/proyectos/x.py"
    assert sanitize(r"C:\Users\Pau\Docs\a.txt", home=r"C:\Users\Pau") == r"~\Docs\a.txt"
    assert "sk-abc123456789012345678901" not in sanitize("key sk-abc123456789012345678901 fin", home=home)
    assert "Bearer" not in sanitize("Authorization: Bearer eyJhbGciOi.aaa.bbb", home=home)


def test_preview_lista_secciones_y_nunca_incluye_contenido(client, tmp_path):
    from app.core.workspace import Workspace, get_workspace_root
    (tmp_path / "ws").mkdir(exist_ok=True)
    Workspace(root=get_workspace_root()).write("secreto.md", "CONTENIDO_PRIVADO_DEL_USUARIO")
    j = client.get("/api/support/preview").json()
    nombres = [s["name"] for s in j["sections"]]
    for esperado in ("versiones", "modelos", "contexto", "errores", "migraciones", "disco", "red"):
        assert esperado in nombres
    assert "CONTENIDO_PRIVADO_DEL_USUARIO" not in json.dumps(j)
    assert j["never_included"], "debe decir qué nunca se incluye"


def test_zip_contiene_solo_lo_previsto_y_ruta_con_tilde(client):
    import logging
    logging.getLogger("andromeda.test").error("Fallo leyendo %s/datos/privado.txt", __import__("pathlib").Path.home())
    r = client.post("/api/support/export")
    assert r.status_code == 200
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert set(z.namelist()) >= {"informe.json", "errores-recientes.txt", "red.json", "LEEME.txt"}
    todo = b"".join(z.read(n) for n in z.namelist()).decode("utf-8", "replace")
    assert str(__import__("pathlib").Path.home()) not in todo
    assert "memory.db" not in z.namelist() and not any(n.endswith(".db") for n in z.namelist())


def test_red_sin_detalle_ni_contenido(client):
    from app.core.netpolicy import policy
    policy._add("buscar en la web", "duckduckgo.com", "consulta: mi contraseña es 1234", True)
    z = zipfile.ZipFile(io.BytesIO(client.post("/api/support/export").content))
    red = z.read("red.json").decode("utf-8")
    assert "duckduckgo.com" in red and "contraseña" not in red


def test_guardar_escribe_el_zip_en_la_carpeta_de_datos(client, tmp_path):
    j = client.post("/api/support/save").json()
    from pathlib import Path
    assert j["success"] and Path(j["path"]).is_file() and j["path"].startswith(str(tmp_path))
    assert zipfile.ZipFile(j["path"]).testzip() is None
