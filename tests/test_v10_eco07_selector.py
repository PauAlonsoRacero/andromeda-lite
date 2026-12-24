"""ECO-07 (selector de estilos): los estilos de salida de los plugins se listan, se aprueban y llegan al prompt del agente; con límites de tamaño."""
import shutil
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.core import styles  # noqa: E402
from app.skills import compat  # noqa: E402

DEMO = Path(__file__).parent / "fixtures" / "plugins" / "compat-demo"
SID = "plug-compat-demo-breve"


def _plugin_con_estilos(raiz: Path, n: int, largo: int = 50) -> Path:
    d = raiz / "muchos"
    (d / "output-styles").mkdir(parents=True)
    for i in range(n):
        (d / "output-styles" / f"s{i:02d}.md").write_text(f"---\nname: Estilo {i}\n---\n{'a ' * largo}\n", encoding="utf-8")
    return d


def test_lista_estilos_pendientes_y_aprobados(tmp_path):
    lst = compat.list_styles([("compat-demo", "Demo", DEMO)], tmp_path)
    assert [(s["id"], s["approved"], s["plugin"]) for s in lst] == [(SID, False, "compat-demo")]
    assert lst[0]["label"] == "Breve" and 0 < lst[0]["chars"] <= compat.MAX_STYLE and len(lst[0]["preview"]) <= 160
    compat.stage(DEMO, "compat-demo", tmp_path)
    compat.approve("compat-demo", "style", SID, tmp_path)
    assert compat.list_styles([("compat-demo", "Demo", DEMO)], tmp_path)[0]["approved"] is True
    compat.revoke("compat-demo", "style", SID, tmp_path)
    assert compat.list_styles([("compat-demo", "Demo", DEMO)], tmp_path)[0]["approved"] is False


def test_limites_de_tamano_por_plugin_texto_y_etiqueta(tmp_path):
    d = _plugin_con_estilos(tmp_path, compat.MAX_STYLES_PER_PLUGIN + 7, largo=2000)
    lst = compat.list_styles([("muchos", "Muchos", d)], tmp_path / "datos")
    assert len(lst) == compat.MAX_STYLES_PER_PLUGIN
    assert all(s["chars"] <= compat.MAX_STYLE and len(s["label"]) <= compat.MAX_STYLE_LABEL for s in lst)
    compat.stage(d, "muchos", tmp_path / "datos")
    sid = lst[0]["id"]
    compat.approve("muchos", "style", sid, tmp_path / "datos")
    assert len(compat.approved_styles(tmp_path / "datos")[sid]) <= compat.MAX_STYLE + 80   # tope también al aplicar


def test_tope_de_estilos_aprobados(tmp_path):
    d = _plugin_con_estilos(tmp_path, compat.MAX_STYLES_PER_PLUGIN)
    datos = tmp_path / "datos"
    compat.stage(d, "muchos", datos)
    ids = [s["id"] for s in compat.list_styles([("muchos", "M", d)], datos)]
    assert all(compat.approve("muchos", "style", i, datos)["ok"] for i in ids[:compat.MAX_STYLES_APPROVED])
    otro = _plugin_con_estilos(tmp_path / "o", 1)
    compat.stage(otro, "otro", datos)
    r = compat.approve("otro", "style", compat.list_styles([("otro", "O", otro)], datos)[0]["id"], datos)
    assert r["ok"] is False and str(compat.MAX_STYLES_APPROVED) in r["error"]
    assert compat.approve("muchos", "style", ids[0], datos)["ok"] is True                    # re-aprobar uno ya aprobado no consume cupo


def test_estilo_aprobado_se_aplica_y_revocado_vuelve_a_normal(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    compat.stage(DEMO, "compat-demo", tmp_path)
    compat.approve("compat-demo", "style", SID, tmp_path)
    assert "dos frases" in styles.style_directive(SID)
    compat.revoke("compat-demo", "style", SID, tmp_path)
    assert styles.style_directive(SID) == ""
    assert styles.style_directive("plug-x" + "y" * 200) == ""


def test_id_de_estilo_de_plugin_cabe_en_el_esquema():
    from pydantic import ValidationError

    from app.models.schemas import ChatRequest
    base = {"prompt": "hola"}
    assert ChatRequest(**base, response_style="plug-" + "a" * 75).response_style
    with pytest.raises(ValidationError):
        ChatRequest(**base, response_style="p" * 81)


@pytest.fixture()
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "w"))
    (tmp_path / "w").mkdir()
    ud = tmp_path / "d" / "plugins"
    ud.mkdir(parents=True)
    shutil.copytree(DEMO, ud / "compat-demo")
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        c.headers.update({"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"})
        yield c


def test_ruta_de_estilos_aprobar_y_revocar(cli):
    j = cli.get("/api/plugins/styles").json()
    mio = [s for s in j["styles"] if s["id"] == SID]
    assert mio and mio[0]["approved"] is False and j["max_approved"] == compat.MAX_STYLES_APPROVED and j["max_chars"] == compat.MAX_STYLE
    assert cli.post("/api/plugins/compat-demo/compat/approve", json={"kind": "style", "name": SID}).status_code == 400      # sin preparar
    assert cli.post("/api/plugins/compat-demo/compat/stage").status_code == 200
    assert cli.post("/api/plugins/compat-demo/compat/approve", json={"kind": "style", "name": SID}).status_code == 200
    assert [s for s in cli.get("/api/plugins/styles").json()["styles"] if s["id"] == SID][0]["approved"] is True
    assert cli.post("/api/plugins/compat-demo/compat/revoke", json={"kind": "style", "name": SID}).status_code == 200
    assert [s for s in cli.get("/api/plugins/styles").json()["styles"] if s["id"] == SID][0]["approved"] is False
    assert cli.get("/api/plugins/compat-demo").status_code == 200                              # `/styles` no tapa la ficha de un plugin
