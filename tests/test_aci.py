"""§4.18-4 — diseño de herramientas para el modelo: descripciones útiles, errores que dicen qué hacer, herramientas peligrosas anotadas."""
import pytest

from app.agent.registry import build_registry
from app.agent.tools import ToolContext, ToolError
from app.core.workspace import Workspace

REG = build_registry(memory=True, memory_write=True)
BASICAS = ["read_file", "list_dir", "find_files", "search_files", "search_chats", "write_file", "edit_file", "copy", "move", "delete",
           "find_symbol", "read_symbol", "fetch_url"]


@pytest.mark.parametrize("name", BASICAS)
def test_la_descripcion_dice_cuando_usarla_y_trae_ejemplo(name):
    d = REG.get(name).description
    assert len(d) >= 90, f"{name}: descripción demasiado corta"
    assert "Ej." in d, f"{name}: falta un ejemplo"
    assert any(w in d for w in ("Úsala", "úsala", "Úsalo", "usa ", "Usa ", "para cambiar", "Lee antes", "Úsala")), f"{name}: no dice cuándo usarla"


def test_las_herramientas_con_alternativa_se_remiten_entre_si():
    assert "search_files" in REG.get("read_file").description and "search_files" in REG.get("find_files").description
    assert "find_files" in REG.get("search_files").description or "find_symbol" in REG.get("search_files").description
    assert "edit_file" in REG.get("write_file").description and "read_symbol" in REG.get("read_file").description


def test_los_parametros_de_ruta_explican_el_formato():
    for n in ("read_file", "write_file", "edit_file", "delete"):
        assert "relativa" in REG.get(n).parameters["properties"]["path"]["description"]


@pytest.mark.parametrize("ruta,pista", [("/etc/passwd", "ruta relativa al proyecto"), ("../x.txt", "no se puede salir del proyecto")])
def test_los_errores_de_ruta_dicen_como_escribirla(tmp_path, ruta, pista):
    with pytest.raises(ToolError, match=pista):
        REG.call("read_file", {"path": ruta}, ToolContext(Workspace(root=tmp_path)), "act")


def test_peligrosas_anotadas():
    destructivas = {n for n in REG.names("act") if REG.get(n).danger == "destructive"}
    assert {"write_file", "edit_file", "move", "delete"} <= destructivas
    assert REG.get("fetch_url").danger == "network"
    assert REG.get("read_file").danger == "" and REG.get("find_symbol").danger == ""


def test_el_listado_de_herramientas_expone_el_peligro():
    from fastapi.testclient import TestClient

    from app import create_app
    with TestClient(create_app()) as c:
        r = c.get("/api/agent/tools").json()
        assert r["danger"]["delete"] == "destructive" and "read_file" not in r["danger"]
