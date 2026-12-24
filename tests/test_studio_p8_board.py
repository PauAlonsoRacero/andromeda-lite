"""P8 — pizarra: colocación sin solapes, conectores que rodean las notas, y Excalidraw de ida y vuelta (también desde el PNG y el SVG)."""
from __future__ import annotations

import base64
import io
import json
import random
import re
import zlib

import pytest
from PIL import Image

from app.artifacts.importers import ImportRejected, import_file
from app.artifacts.kinds import get
from app.artifacts.store import ArtifactStore
from app.environments import board_layout as BL
from app.environments import design_system as D
from app.environments import excalidraw as X

PASOS = ["Petición", "¿Hay sesión?", "Entrar", "Validar datos", "¿Válidos?", "Guardar", "Avisar por correo", "Mostrar error", "Registro", "Fin"]
LINKS = [(1, 2, ""), (2, 3, "No"), (2, 4, "Sí"), (3, 4, ""), (4, 5, ""), (5, 6, "Sí"), (5, 8, "No"), (6, 7, ""), (6, 9, ""), (7, 10, ""), (9, 10, ""), (8, 4, "Reintentar")]


def _diez() -> dict:
    forma = {2: "diamond", 5: "diamond", 1: "ellipse", 10: "ellipse"}
    return {"nodes": [{"id": f"n{i}", "kind": "shape", "shape": forma.get(i, "rect"), "text": t, "x": 0, "y": 0, "w": 200, "h": 80, "color": "#d3e4fd"} for i, t in enumerate(PASOS, 1)],
            "edges": [{"id": f"e{k}", "from": f"n{a}", "to": f"n{b}", "label": t} for k, (a, b, t) in enumerate(LINKS, 1)], "groups": []}


def _store(tmp_path):
    return ArtifactStore(tmp_path / "arts")


@pytest.mark.parametrize("direccion", ["right", "down"])
def test_diez_nodos_sin_solapes_ni_flechas_por_encima(tmp_path, direccion):
    s = _store(tmp_path)
    a = s.create("whiteboard", "Flujo", _diez())
    c = s.patch(a["id"], a["revision"], [{"op": "arrange", "direction": direccion}])["content"]
    p = BL.problems(c)
    assert p["overlaps"] == [] and p["through"] == [] and p["crossings"] <= 1
    assert all(len(e["points"]) >= 2 for e in c["edges"])
    for e in c["edges"]:                                                    # todo en ángulo recto
        assert all(q[0] == r[0] or q[1] == r[1] for q, r in zip(e["points"], e["points"][1:], strict=False))
    otra = s.create("whiteboard", "Flujo", _diez())
    assert s.patch(otra["id"], otra["revision"], [{"op": "arrange", "direction": direccion}])["content"] == c      # determinista


def test_los_grupos_no_pisan_notas_ajenas():
    c = _diez()
    c["groups"] = [{"id": "g1", "label": "Acceso"}, {"id": "g2", "label": "Datos"}]
    for n in c["nodes"]:
        k = int(n["id"][1:])
        if k in (2, 3):
            n["group"] = "g1"
        elif k in (4, 5, 8):
            n["group"] = "g2"
    from app.artifacts.gen.board import arrange
    arrange(c, "flujo")
    p = BL.problems(c)
    assert p["overlaps"] == [] and p["through"] == []


def test_muchas_pizarras_al_azar_sin_solapes():
    r = random.Random(7)
    for _ in range(25):
        n = r.randint(3, 24)
        nodes = [{"id": f"n{i}", "kind": "note", "text": "x" * r.randint(1, 160), "x": 0, "y": 0, "w": 200, "h": 80} for i in range(n)]
        edges = [{"id": f"e{k}", "from": f"n{a}", "to": f"n{b}", "label": ""} for k, (a, b) in enumerate({tuple(r.sample(range(n), 2)) for _ in range(r.randint(1, n + 6))})]
        from app.artifacts.gen.board import arrange
        c = {"nodes": nodes, "edges": edges, "groups": []}
        arrange(c, "flujo")
        p = BL.problems(c)
        assert p["overlaps"] == [] and p["through"] == []


def test_menos_cruces_que_en_el_orden_de_llegada():
    ids = [f"a{i}" for i in range(4)] + [f"b{i}" for i in range(4)]
    es = [("a0", "b3"), ("a1", "b2"), ("a2", "b1"), ("a3", "b0")]
    p = BL.layered({i: (100, 40) for i in ids}, es)
    assert sorted((p[a][1], p[b][1]) for a, b in es) == sorted((p[a][1], p[a][1]) for a, _ in es)


def test_mover_una_nota_no_deja_la_flecha_colgando(tmp_path):
    s = _store(tmp_path)
    a = s.create("whiteboard", "x", _diez())
    c = s.patch(a["id"], a["revision"], [{"op": "arrange"}])["content"]
    c["nodes"][0]["x"] += 500
    por = {n["id"]: n for n in c["nodes"]}
    e = c["edges"][0]
    assert BL.path_of(e, por[e["from"]], por[e["to"]]) is None


def _colocada(tmp_path, tema=None):
    s = _store(tmp_path)
    c = _diez()
    c["groups"] = [{"id": "g1", "label": "Acceso", "color": "#d8f0dc"}]
    c["nodes"][1]["group"] = c["nodes"][2]["group"] = "g1"
    c["nodes"].append({"id": "libre", "kind": "text", "text": "Texto suelto <b>&\nsegunda línea «ñ» 中文", "x": 0, "y": 0, "w": 200, "h": 60})
    c["nodes"].append({"id": "nota", "kind": "note", "text": "Una nota", "x": 0, "y": 0, "w": 200, "h": 60, "color": "#fff3bf"})
    if tema:
        c["theme"] = D.to_content(D.resolve(tema))
    a = s.create("whiteboard", "Flujo", c)
    return s, s.patch(a["id"], a["revision"], [{"op": "arrange"}])


@pytest.mark.parametrize("fmt, nombre", [("excalidraw", "x.excalidraw"), ("png", "x.png"), ("png@3x", "x.png"), ("svg", "x.svg"), ("svg-dark", "x.svg"), ("png-dark@2x", "x.png")])
def test_ida_y_vuelta_completa(tmp_path, fmt, nombre):
    s, a = _colocada(tmp_path)
    r = import_file(nombre, s.export(a["id"], fmt)[0])
    c, d = a["content"], r["content"]
    assert r["type"] == "whiteboard" and r["report"]["dropped"] == []
    sin_color = lambda ns: [{k: v for k, v in n.items() if k != "color"} for n in ns]      # noqa: E731 — en oscuro los colores se adaptan
    assert sin_color(d["nodes"]) == sin_color(c["nodes"]) and d["edges"] == c["edges"] and d["groups"] == c["groups"]
    if "dark" not in fmt:
        assert d["nodes"] == c["nodes"]


def test_la_escena_es_valida_para_excalidraw(tmp_path):
    s, a = _colocada(tmp_path)
    data, mime, nombre = s.export(a["id"], "excalidraw")
    d = json.loads(data)
    assert mime == X.MIME and nombre == "Flujo.excalidraw" and d["type"] == "excalidraw" and d["version"] == 2
    por = {e["id"]: e for e in d["elements"]}
    assert len(por) == len(d["elements"])
    for e in d["elements"]:
        for b in e["boundElements"]:
            assert b["id"] in por
        if e["type"] == "text" and e["containerId"]:
            assert {"type": "text", "id": e["id"]} in por[e["containerId"]]["boundElements"]
        if e["type"] == "arrow":
            for k in ("startBinding", "endBinding"):
                assert {"type": "arrow", "id": e["id"]} in por[e[k]["elementId"]]["boundElements"] and e[k]["fixedPoint"] != [0.5, 0.5]
            assert e["points"][0] == [0, 0] and e["elbowed"]
    marco = next(e for e in d["elements"] if e["type"] == "frame")
    assert marco["name"] == "Acceso" and sum(e["frameId"] == marco["id"] for e in d["elements"]) >= 4


def test_el_metadato_del_png_es_el_de_excalidraw(tmp_path):
    s, a = _colocada(tmp_path)
    im = Image.open(io.BytesIO(s.export(a["id"], "png")[0]))
    d = json.loads(im.text[X.MIME])
    assert d["version"] == "1" and d["encoding"] == "bstring" and d["compressed"] is True
    assert json.loads(zlib.decompress(d["encoded"].encode("latin-1")))["type"] == "excalidraw"
    svg = s.export(a["id"], "svg")[0].decode()
    b = re.search(r"<!-- payload-start -->\s*(.+?)\s*<!-- payload-end -->", svg)[1]
    assert "payload-version:2" in svg and json.loads(base64.b64decode(b).decode("latin-1"))["encoding"] == "bstring"


def test_escalas_y_modo_oscuro(tmp_path):
    s, a = _colocada(tmp_path)
    im = {f: Image.open(io.BytesIO(s.export(a["id"], f)[0])).convert("RGB") for f in ("png", "png@2x", "png@3x", "png-dark")}
    w, h = im["png"].size
    assert abs(im["png@2x"].width - 2 * w) <= 2 and abs(im["png@3x"].height - 3 * h) <= 3 and im["png-dark"].size == (w, h)
    assert im["png"].getpixel((2, 2)) == (255, 255, 255) and sum(im["png-dark"].getpixel((2, 2))) < 120
    from app.artifacts.kinds.board import Skin
    from app.environments.color import contrast
    for tema in (None, *D.THEME_IDS):
        for oscuro in (False, True):
            K = Skin({"theme": D.to_content(D.resolve(tema))} if tema else {}, oscuro)
            for color in ("#fff3bf", "#d3e4fd", "#212529", "#ffffff", "#c8102e"):
                f = K.fill({"kind": "note", "color": color})
                assert contrast(K.ink(f), f) >= 4.5
            assert contrast(K.line, K.bg) >= 3


def test_d2(tmp_path):
    s, a = _colocada(tmp_path)
    t = s.export(a["id"], "d2")[0].decode()
    assert 'shape: diamond' in t and '"g1"."n2" -> "g1"."n3": "No"' in t and '"g1": "Acceso" {' in t
    assert X._q('a "b" ${x}\n\\') == '"a \\"b\\" \\${x}\\n\\\\"'


def test_importar_lo_que_no_vale():
    im = io.BytesIO()
    Image.new("RGB", (4, 4)).save(im, "PNG")
    bomba = json.dumps({"version": "1", "encoding": "bstring", "compressed": True, "encoded": zlib.compress(b" " * (X.MAX_JSON + 10)).decode("latin-1")}, ensure_ascii=False)
    with pytest.raises(X.SceneError, match="grande"):
        X._unpack(bomba)
    for nombre, data in (("a.png", im.getvalue()), ("a.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>"), ("a.excalidraw", b"{}"), ("a.excalidraw", b"\xff\xfe"), ("a.excalidraw", b"[" * 5000)):
        with pytest.raises(ImportRejected):
            import_file(nombre, data)


def test_escena_ajena_con_ids_largos_y_cosas_sin_equivalente():
    e = [{"id": "Zx8_abcdefghijklmnopqrstuvwxyz", "type": "rectangle", "x": 1.234, "y": -5, "width": 90, "height": 40, "backgroundColor": "transparent", "boundElements": None},
         {"id": "t1", "type": "text", "containerId": "Zx8_abcdefghijklmnopqrstuvwxyz", "text": "Hola\n<script>", "x": 0, "y": 0, "width": 1, "height": 1},
         {"id": "b", "type": "ellipse", "x": 300, "y": 0, "width": 90, "height": 40, "customData": "raro"}, {"id": "borrado", "type": "rectangle", "isDeleted": True},
         {"id": "f", "type": "arrow", "x": 91, "y": 15, "points": [[0, 0], [200, 5]], "startBinding": {"elementId": "Zx8_abcdefghijklmnopqrstuvwxyz"}, "endBinding": {"elementId": "b"}},
         {"id": "g", "type": "freedraw", "points": [[0, 0]]}, {"id": "h", "type": "line", "points": [[0, 0], [1, 1]]}, "nada", {"type": "x"}]
    r = import_file("a.excalidraw", json.dumps({"type": "excalidraw", "elements": e}).encode())
    c = r["content"]
    assert [n["text"] for n in c["nodes"]] == ["Hola\n<script>", ""] and len(c["edges"]) == 1 and c["edges"][0]["from"] == c["nodes"][0]["id"]
    assert {d["code"] for d in r["report"]["dropped"]} == {"board_freedraw", "board_suelto"}
    get("whiteboard").validate(c)
