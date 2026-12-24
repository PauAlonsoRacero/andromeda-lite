"""Lote UI-C — Crear (artefactos) al estilo Claude: lo que la nueva interfaz necesita del servidor.
Renombrar y borrar (a la papelera) desde el menú del título, lista de tareas en documentos (exporta [x]/[ ]), diapositiva de
tabla (PPTX con tabla real y PDF) y trazo de lápiz en diseño (SVG, PNG y PDF). Todo por HTTP real, cada exportación se reabre."""
import io

import pytest

from test_create_entornos import _crear, _export, _parche, client  # noqa: F401  (fixture compartida)


def test_renombrar_y_borrar_artefacto(client):  # noqa: F811
    a = _crear(client, "docs", "blank")
    r = client.post(f"/api/art/{a['id']}/title", json={"title": "  Informe   final "})
    assert r.status_code == 200 and r.json()["title"] == "Informe final" and r.json()["revision"] == a["revision"] + 1
    r = client.post(f"/api/art/{a['id']}/title", json={"title": "  "})
    assert r.status_code == 400 and r.json()["error_key"] == "err.invalid_request"
    r = client.post(f"/api/art/{a['id']}/delete")
    assert r.status_code == 200 and r.json()["trashed"] is True
    assert all(x["id"] != a["id"] for x in client.get("/api/art").json()["artifacts"])
    assert client.get(f"/api/art/{a['id']}").status_code == 404
    assert client.post("/api/art/000000000000/delete").status_code == 404
    assert client.post("/api/art/zz/title", json={"title": "x"}).status_code == 404


def test_duplicar_es_crear_con_el_contenido(client):  # noqa: F811
    a = _crear(client, "slides", "propuesta")
    r = client.post("/api/art", json={"type": "slides", "title": "Prueba (copia)", "content": a["content"]})
    assert r.status_code == 200 and r.json()["content"] == a["content"] and r.json()["id"] != a["id"]


def test_lista_de_tareas_en_documento(client):  # noqa: F811
    a = _crear(client, "docs", "blank")
    a = _parche(client, a, [{"op": "set", "path": "/blocks", "value": [
        {"type": "list", "items": [{"text": "Hecho", "checked": True}, {"text": "Pendiente", "checked": False}]}]}])
    md = _export(client, a, "md").decode()
    assert "- [x] Hecho" in md and "- [ ] Pendiente" in md
    from docx import Document
    textos = "\n".join(p.text for p in Document(io.BytesIO(_export(client, a, "docx"))).paragraphs)
    assert "[x] Hecho" in textos and "[ ] Pendiente" in textos
    assert _export(client, a, "pdf")[:4] == b"%PDF"


def test_diapositiva_de_tabla(client):  # noqa: F811
    a = _crear(client, "slides", "blank")
    a = _parche(client, a, [{"op": "add", "path": "/slides/1", "value": {"layout": "table", "title": "Datos",
                                                                         "table": {"header": ["Mes", "Ventas"], "rows": [["Enero", "10"]]}}}])
    from pptx import Presentation
    prs = Presentation(io.BytesIO(_export(client, a, "pptx")))
    tablas = [s.table for s in prs.slides[1].shapes if s.has_table]
    assert tablas and tablas[0].cell(1, 1).text == "10"
    assert _export(client, a, "pdf")[:4] == b"%PDF"
    r = client.post(f"/api/art/{a['id']}/patch", json={"base_revision": a["revision"], "ops": [
        {"op": "add", "path": "/slides/1/table/rows/0/0", "value": "x" * 81}]})
    assert r.status_code == 400


def test_trazo_de_lapiz_en_diseno(client):  # noqa: F811
    a = _crear(client, "design", "post")
    trazo = {"id": "path-1", "type": "path", "x": 100, "y": 100, "w": 200, "h": 100, "stroke": "#ff0000", "strokeWidth": 6,
             "points": [0, 0, 500, 1000, 1000, 0]}
    a = _parche(client, a, [{"op": "add", "path": "/artboards/0/layers/0", "value": trazo}])
    svg = _export(client, a, "svg").decode()
    assert "<polyline" in svg and "100,100 200,200 300,100" in svg
    from PIL import Image
    img = Image.open(io.BytesIO(_export(client, a, "png"))).convert("RGB")
    assert img.getpixel((200, 198))[0] > 200 and img.getpixel((200, 198))[1] < 80
    assert _export(client, a, "pdf")[:4] == b"%PDF"
    for malo in ([0, 0], [0, 0, 1001, 5], [0, 0, 1, True]):
        r = client.post(f"/api/art/{a['id']}/patch", json={"base_revision": a["revision"], "ops": [
            {"op": "add", "path": "/artboards/0/layers/0/points", "value": malo}]})
        assert r.status_code == 400, malo
    r = client.post(f"/api/art/{a['id']}/patch", json={"base_revision": a["revision"], "ops": [
        {"op": "add", "path": "/artboards/0/layers/1/points", "value": [0, 0, 1, 1]}]})
    assert r.status_code == 400


@pytest.mark.parametrize("fuente", ["ArtifactStudio.jsx"])
def test_el_estudio_usa_las_rutas_nuevas(fuente):
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "frontend/src/components" / fuente).read_text(encoding="utf-8")
    assert "/title`" in src and "/delete`" in src


def test_perfiles_y_convenciones_fuera_del_proyecto_y_sus_rutas(client):  # noqa: F811
    """Los perfiles (NEW-53) y las convenciones (NEW-45) no salen en la página del proyecto: se gestionan en Configuración →
    Memoria, y sus rutas siguen respondiendo."""
    from pathlib import Path
    front = Path(__file__).resolve().parents[1] / "frontend/src/components"
    pagina = (front / "ProjectsPanel.jsx").read_text(encoding="utf-8")
    assert "ProjectSettings" not in pagina and "/api/conventions" not in pagina and not (front / "ProjectSettings.jsx").exists()
    src = (front / "MemoryExtras.jsx").read_text(encoding="utf-8")
    assert "/api/personas" in src and "/api/conventions/" in src
    assert client.get("/api/personas").status_code == 200
    r = client.get("/api/conventions/pj-uic-1")
    assert r.status_code in (200, 404), r.text
