"""ART-06: pizarra con lienzo SVG propio (ADR docs/dev/adr-art06-pizarra.md). Límites de 2000 nodos y 4000 aristas, exportación
SVG/PNG desde el modelo (no desde el DOM) que se reabre, sin red ni recursos externos, y sin dependencias de lienzo de terceros."""
import io
import json
import re
from pathlib import Path

import pytest

from app.artifacts.kinds import board
from app.artifacts.store import ArtifactStore

RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture
def st(tmp_path):
    return ArtifactStore(tmp_path / "art")


def test_art06_limites_de_nodos_y_aristas():
    assert (board.MAX_NODES, board.MAX_EDGES) == (2000, 4000)
    k = board.Board()
    nodos = [{"id": f"n{i}", "x": 0, "y": 0, "w": 10, "h": 10, "text": "", "kind": "note"} for i in range(board.MAX_NODES + 1)]
    with pytest.raises(ValueError, match="2000"):
        k.validate({"nodes": nodos, "edges": [], "groups": []})
    k.validate({"nodes": nodos[:-1], "edges": [], "groups": []})


def test_art06_svg_es_xml_valido_sin_recursos_externos(st):
    a = st.create("whiteboard", "W", template="flujo")
    svg, mime, _ = st.export(a["id"], "svg")
    assert mime == "image/svg+xml"
    texto = svg.decode("utf-8")
    assert re.findall(r'https?://[^"\s]+', texto) == ["http://www.w3.org/2000/svg"]   # solo el espacio de nombres
    for prohibido in ("<image", "<foreignObject", "<script", "href="):
        assert prohibido not in texto


def test_art06_png_se_reabre_con_el_tamano_del_modelo(st):
    from PIL import Image
    a = st.create("whiteboard", "W", template="flujo")
    contenido = st.get(a["id"])["content"]
    png, mime, _ = st.export(a["id"], "png")
    im = Image.open(io.BytesIO(png))
    ancho = max(n["x"] + n["w"] for n in contenido["nodes"]) + 40
    alto = max(n["y"] + n["h"] for n in contenido["nodes"]) + 40
    assert mime == "image/png" and im.size == (ancho, alto)


def test_art06_json_exportado_es_el_modelo_declarativo(st):
    a = st.create("whiteboard", "W", template="flujo")
    data, _, _ = st.export(a["id"], "json")
    m = json.loads(data)
    assert set(m) == {"nodes", "edges", "groups"} and len(m["nodes"]) == 3 and len(m["edges"]) == 2


def test_art06_sin_dependencias_de_lienzo_de_terceros():
    pkg = json.loads((RAIZ / "frontend" / "package.json").read_text(encoding="utf-8"))
    deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
    assert not [d for d in deps if "excalidraw" in d or "tldraw" in d]
