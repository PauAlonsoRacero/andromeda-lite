"""Traspaso diseño→implementación (turnos 12–16): /api/files/copy e instrucciones globales del usuario."""
import logging
from types import SimpleNamespace

import pytest

logging.disable(logging.CRITICAL)


def _crear(c, ruta, texto="uno"):
    assert c.post("/api/files/write", json={"path": ruta, "content": texto}).status_code == 200


def test_copy_duplica_el_archivo(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    with _client(tmp_path, monkeypatch) as c:
        _crear(c, "a.txt", "hola")
        r = c.post("/api/files/copy", json={"src": "a.txt", "dst": "a copia.txt"})
        assert r.status_code == 200 and r.json()["success"] is True
        assert c.get("/api/files/read", params={"path": "a copia.txt"}).json()["content"] == "hola"
        assert c.get("/api/files/read", params={"path": "a.txt"}).json()["content"] == "hola"


def test_copy_no_pisa_un_destino_existente_sin_overwrite(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    with _client(tmp_path, monkeypatch) as c:
        _crear(c, "a.txt", "A")
        _crear(c, "b.txt", "B")
        r = c.post("/api/files/copy", json={"src": "a.txt", "dst": "b.txt"})
        assert r.status_code == 400
        assert c.get("/api/files/read", params={"path": "b.txt"}).json()["content"] == "B"
        r = c.post("/api/files/copy", json={"src": "a.txt", "dst": "b.txt", "overwrite": True})
        assert r.status_code == 200
        assert c.get("/api/files/read", params={"path": "b.txt"}).json()["content"] == "A"


def test_copy_rechaza_rutas_fuera_del_workspace_y_origen_inexistente(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    with _client(tmp_path, monkeypatch) as c:
        _crear(c, "a.txt")
        for src, dst in (("../fuera.txt", "x.txt"), ("a.txt", "../fuera.txt"), ("a.txt", "/etc/x"), ("no-existe.txt", "x.txt")):
            assert c.post("/api/files/copy", json={"src": src, "dst": dst}).status_code == 400, (src, dst)


def _parts():
    from app.core.prompt_builder import PromptParts
    return PromptParts()


def test_instrucciones_globales_entran_en_el_contexto():
    from app.core.prompt_builder import add_user_instructions
    p = _parts()
    assert add_user_instructions(p, SimpleNamespace(user_instructions="  Responde breve  ")) is True
    assert "INSTRUCCIONES DEL USUARIO" in p.documents and "Responde breve" in p.documents


def test_instrucciones_van_antes_de_otros_documentos():
    from app.core.prompt_builder import add_user_instructions
    p = _parts()
    p.documents = "FRAGMENTO RAG"
    add_user_instructions(p, SimpleNamespace(user_instructions="X"))
    assert p.documents.index("INSTRUCCIONES DEL USUARIO") < p.documents.index("FRAGMENTO RAG")


@pytest.mark.parametrize("valor", [None, "", "   \n"])
def test_instrucciones_vacias_no_anaden_nada(valor):
    from app.core.prompt_builder import add_user_instructions
    p = _parts()
    assert add_user_instructions(p, SimpleNamespace(user_instructions=valor)) is False
    assert p.documents == ""


def test_el_esquema_limita_las_instrucciones_a_8000():
    from pydantic import ValidationError

    from app.models.schemas import ChatRequest
    base = {"prompt": "hola"}
    assert ChatRequest(**base, user_instructions="x" * 8000).user_instructions
    with pytest.raises(ValidationError):
        ChatRequest(**base, user_instructions="x" * 8001)
