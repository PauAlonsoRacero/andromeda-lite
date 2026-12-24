"""StudioCraft P3: VisionCore y DesignGuard en CPU, y complementos con suma comprobada."""
import copy
import hashlib
import io
import zipfile

import httpx
import pytest
from PIL import Image, ImageDraw

from app.environments import design_system as D
from app.environments import packs as P
from app.environments import scene
from app.vision import core as V
from app.vision import design_guard as G
from app.vision import packs as VP


def lienzo(*cajas, size=(800, 450), bg="#ffffff"):
    im = Image.new("RGB", size, bg)
    d = ImageDraw.Draw(im)
    for x, y, w, h, c in cajas:
        d.rectangle((x, y, x + w, y + h), fill=c)
    return im


# ── Set-of-Mark ──
def test_set_of_mark_en_cpu_numera_y_situa():
    im = lienzo((60, 60, 160, 80, "#c8102e"), (400, 60, 200, 80, "#1f3a68"), (60, 300, 500, 90, "#111111"))
    r = V.detect_and_mark(im)
    assert r["method"] == "cpu" and [m["mark"] for m in r["marks"]] == [1, 2, 3]
    for m, (x, y, w, h) in zip(r["marks"], [(60, 60, 160, 80), (400, 60, 200, 80), (60, 300, 500, 90)], strict=True):
        assert abs(m["x"] - x) <= 10 and abs(m["y"] - y) <= 10 and abs(m["w"] - w) <= 20 and abs(m["h"] - h) <= 20
    assert r["image"].tobytes() != im.tobytes() and im.getpixel((60, 40)) == (255, 255, 255)      # la original no se toca


def test_set_of_mark_con_cajas_exactas_de_la_composicion():
    b = scene.compose({"layout_id": "hero", "title": "Hola", "subtitle": "Mundo"}, D.resolve()).board
    r = V.detect_and_mark(V.render(b), V.board_boxes(b))
    assert r["method"] == "boxes" and [m["text"] for m in r["marks"]] == ["Hola", "Mundo"] and all(m["id"] for m in r["marks"])


def test_render_respeta_los_tamanos_y_no_agranda():
    b = scene.compose({"layout_id": "hero", "title": "Hola"}, D.resolve()).board
    assert max(V.render(b).size) == 1568 and max(V.render(b, dense=True).size) == 2200
    assert V.render(V.png(lienzo())).size == (800, 450)
    assert max(V.render(V.png(lienzo(size=(4000, 1000)))).size) == 1568


def test_render_pdf():
    from app.environments.layers import render_pdf
    pytest.importorskip("pypdfium2")
    b = scene.compose({"layout_id": "hero", "title": "Hola"}, D.resolve()).board
    assert max(V.render(render_pdf([b]), page=0).size) == 1568
    with pytest.raises(V.VisionError, match="no existe"):
        V.render(render_pdf([b]), page=3)


def test_crop_zoom():
    im = lienzo((100, 100, 50, 50, "#c8102e"))
    z = V.crop_zoom(im, (100, 100, 50, 50), zoom=4, pad=0)
    assert z.size == (200, 200) and z.getpixel((100, 100)) == (200, 16, 46)
    assert V.crop_zoom(im, (0.125, 0.222, 0.0625, 0.111), zoom=1, pad=0).size == (50, 50)
    for malo in ((900, 10, 5, 5), (0, 0, 0, 0), (1, 2, 3), None):
        with pytest.raises(V.VisionError):
            V.crop_zoom(im, malo)


def test_visual_diff_dice_cuanto_y_donde():
    a = lienzo((60, 60, 160, 80, "#c8102e"))
    igual = V.visual_diff(a, a.copy())
    assert igual["ssim"] == 1 and igual["changed"] == 0 and igual["boxes"] == []
    r = V.visual_diff(V.png(a), V.png(lienzo((60, 60, 160, 80, "#c8102e"), (500, 300, 120, 60, "#1f3a68"))))
    assert 0.8 < r["ssim"] < 1 and len(r["boxes"]) == 1
    b = r["boxes"][0]
    assert abs(b["x"] - 500) < 20 and abs(b["y"] - 300) < 20 and abs(b["w"] - 120) < 40 and abs(b["h"] - 60) < 40


# ── vídeo ──
def gif(frames, ms=200):
    b = io.BytesIO()
    frames[0].save(b, "GIF", save_all=True, append_images=frames[1:], duration=ms, disposal=2)
    return b.getvalue()


def test_video_sintetico_de_tres_estados():
    e = [lienzo((40, 40, 200, 100, "#c8102e"), size=(320, 180)), lienzo((160, 90, 140, 80, "#1f3a68"), size=(320, 180)), lienzo((0, 0, 320, 60, "#22693f"), size=(320, 180))]
    datos = gif([e[0]] * 4 + [e[1]] * 4 + [e[2]] * 4)
    r = V.analyze_video(datos, every=0.2)
    assert [k["t"] for k in r["keyframes"]] == [0, 0.8, 1.6]


def test_video_con_fundido_espera_a_que_se_pare():
    a, b = lienzo((40, 40, 200, 100, "#c8102e"), size=(320, 180)), lienzo((160, 90, 140, 80, "#1f3a68"), size=(320, 180))
    datos = gif([a] * 3 + [Image.blend(a, b, k / 5) for k in range(1, 5)] + [b] * 4)
    r = V.analyze_video(datos, every=0.2)
    assert len(r["keyframes"]) == 2 and V.visual_diff(r["keyframes"][1]["image"], b)["ssim"] > 0.97


def test_video_no_valido():
    with pytest.raises(V.VisionError):
        V.analyze_video(V.png(lienzo()))
    with pytest.raises(V.VisionError):
        V.analyze_video(b"no soy un video")


# ── daltonismo y contraste ──
def test_daltonismo_confunde_rojo_y_verde_pero_no_azul_y_amarillo():
    rojo, verde = "#c0392b", "#6f7d1f"
    assert G.delta_e(rojo, verde) > 40
    assert G.delta_e(G.simulate_color(rojo, "deuteranopia"), G.simulate_color(verde, "deuteranopia")) < G.delta_e(rojo, verde) / 2
    assert not G.confusable(["#1f4e9c", "#e0b000"])
    im = lienzo((0, 0, 400, 450, rojo))
    s = G.simulate(im, "deuteranopia")
    px = "#" + "".join(f"{v:02x}" for v in s.getpixel((10, 10)))
    assert G.delta_e(px, G.simulate_color(rojo, "deuteranopia")) < 3
    g = G.simulate(im, "grayscale").getpixel((10, 10))
    assert max(g) - min(g) <= 1
    with pytest.raises(ValueError):
        G.simulate(im, "otra")


@pytest.mark.parametrize("tid", D.THEME_IDS)
def test_las_dos_primeras_series_de_cada_tema_se_distinguen_siempre(tid):
    assert G.confusable(D.resolve(tid).charts()[:3], limit=8) == []


def test_design_guard_encuentra_lo_que_esta_mal():
    base = {"width": 1280, "height": 720, "background": "#ffffff"}
    t = {"type": "text", "x": 100, "y": 100, "w": 600, "h": 60, "fontSize": 40, "color": "#111111"}
    bien = {**base, "layers": [{"id": "a", "text": "Bien", **t}]}
    assert G.audit_board(bien) == [] and G.score([]) == 10
    mal = {**base, "layers": [{"id": "a", "text": "Uno", **t}, {"id": "b", "text": "Dos encima", **t, "y": 110}, {"id": "c", "text": "x" * 80, **t, "y": 400}, {"id": "d", "text": "Pálido", **t, "y": 500, "color": "#dddddd"},
                              {"id": "e", "text": "mini", **t, "y": 600, "fontSize": 6}]}
    f = G.audit_board(mal)
    assert {x["rule"] for x in f} == {"overlap", "overflow", "contrast", "small_text"} and G.score(f) < 6


def test_contraste_sobre_una_imagen_se_mide_en_pixeles():
    import base64
    src = "data:image/png;base64," + base64.b64encode(V.png(lienzo(size=(400, 200), bg="#202020"))).decode()
    b = {"width": 800, "height": 400, "background": "#ffffff", "layers": [{"id": "i", "type": "image", "x": 0, "y": 0, "w": 800, "h": 400, "src": src},
                                                                         {"id": "t", "type": "text", "text": "Hola", "x": 50, "y": 100, "w": 300, "h": 60, "fontSize": 40, "color": "#222222"}]}
    assert [f["rule"] for f in G.audit_board(b)] == ["contrast"]
    b["layers"][1]["color"] = "#ffffff"
    assert G.audit_board(b) == []


@pytest.mark.parametrize("tid", D.THEME_IDS)
def test_los_disenos_bloqueados_pasan_su_propia_auditoria(tid):
    from tests.test_studio_p2_aci import SECS
    for s in SECS:
        for tam in ((1280, 720), (1080, 1920)):
            f = G.audit_board(scene.compose(s, D.resolve(tid), *tam, page="1").board)
            assert G.score(f) >= 9.5, (s["layout_id"], tam, f)


# ── pantallas ──
@pytest.mark.parametrize("html", ["<div style='width:600px'>x</div>", "<style>.a{min-width:30rem}</style><p class='a'>x</p>", "<style>.g{display:grid;grid-template-columns:200px 300px}</style><div class='g'></div>",
                                  "<table><tr>" + "<td>contenido</td>" * 8 + "</tr></table>", "<img width='900' src='data:,'>", "<p>" + "a" * 80 + "</p>"])
def test_desborde_a_390(html):
    v = G.audit_viewports(html)
    assert v["mobile"] and not v["desktop"]


@pytest.mark.parametrize("html", ["<div style='width:600px;max-width:100%'>x</div>", "<style>@media(min-width:800px){.a{width:700px}}</style><p class='a'>x</p>",
                                  "<style>.g{grid-template-columns:repeat(auto-fit,minmax(16rem,1fr))}</style>", "<div style='overflow-x:auto'><table><tr>" + "<td>contenido</td>" * 8 + "</tr></table></div>",
                                  "<style>.a{max-width:900px}</style>"])
def test_lo_adaptable_no_se_marca(html):
    assert G.audit_html(html, 390) == []


def test_cajas_del_dom():
    r = G.audit_boxes([{"id": "ok", "x": 0, "y": 0, "w": 390, "h": 10}, {"id": "mal", "x": 20, "y": 0, "w": 500, "h": 10}, {"id": "corta", "x": 0, "y": 0, "w": 300, "h": 9, "scrollWidth": 500, "clientWidth": 300},
                       {"id": "mueve", "x": 0, "y": 0, "w": 300, "h": 9, "scrollWidth": 500, "clientWidth": 300, "scrolls": True}, {"x": "no"}], 390)
    assert [f["where"] for f in r] == ["mal", "corta"]


# ── recorte y captura ──
def test_quitar_el_fondo_conserva_los_huecos_de_dentro():
    im = lienzo((200, 100, 300, 200, "#c8102e"), (300, 160, 80, 60, "#ffffff"))
    r = V.segment_by_text(im, "quita el fondo")
    a = r["image"].getchannel("A")
    assert a.getpixel((10, 10)) == 0 and a.getpixel((250, 120)) == 255 and a.getpixel((340, 190)) == 255
    assert r["confident"] and r["method"] == "background"


def test_recorte_por_texto_sin_modelo_lo_dice():
    with pytest.raises(V.VisionError, match="RF-DETR"):
        V.segment_by_text(lienzo(), "el perro")
    with pytest.raises(V.VisionError, match="SAM"):
        V.segment_by_text(lienzo(), "la manga izquierda")


class FalsoDetector:
    def run(self, names, feeds):
        np = pytest.importorskip("numpy")
        assert names == ["pred_boxes", "logits", "pred_masks"] and feeds["pixel_values"].shape == (1, 3, 312, 312)
        dets, labels, masks = np.zeros((1, 100, 4), "float32"), np.full((1, 100, 91), -9.0, "float32"), np.full((1, 100, 78, 78), -9.0, "float32")
        dets[0, 0], labels[0, 0, 18] = (0.25, 0.5, 0.3, 0.6), 4.0
        dets[0, 1], labels[0, 1, 1] = (0.75, 0.5, 0.2, 0.6), 0.4
        masks[0, 0, 20:58, 10:30], masks[0, 1, 20:58, 50:66] = 9.0, 9.0
        return dets, labels, masks


def test_rfdetr_decodifica_cajas_y_recorta_el_objeto_pedido():
    im = lienzo((120, 120, 160, 200, "#7a4b22"), (560, 120, 120, 200, "#1f3a68"))
    o = V.objects(im, session=FalsoDetector())
    assert [x["kind"] for x in o] == ["dog", "person"] and round(o[0]["x"]) == 80 and round(o[0]["w"]) == 240
    r = V.segment_by_text(im, "el perro", session=FalsoDetector())
    a = r["image"].getchannel("A")
    assert a.getpixel((200, 200)) == 255 and a.getpixel((620, 200)) == 0 and "mask" not in r["box"]


def test_quitar_un_fondo_que_no_es_liso_usa_la_silueta_si_puede():
    from PIL import Image
    foto = Image.linear_gradient("L").resize((800, 500)).convert("RGB")
    r = V.segment_by_text(foto, "", session=FalsoDetector())
    a = r["image"].getchannel("A")
    assert r["method"] == "rf-detr" and r["confident"] and a.getpixel((200, 250)) == 255 and a.getpixel((620, 250)) == 0 and a.getpixel((5, 5)) == 0
    assert V.segment_by_text(foto, "")["confident"] is False, "sin el complemento se dice que es dudoso"


def test_captura_a_marca_valida_y_tokens_w3c(tmp_path):
    im = lienzo((0, 0, 800, 60, "#7a1f5c"), (60, 120, 400, 12, "#22202a"), (60, 150, 380, 12, "#22202a"), (60, 180, 390, 12, "#22202a"), (60, 260, 140, 40, "#d9822b"), bg="#fbf9f5")
    r = V.screenshot_to_craft(im)
    c = r["brand"]["colors"]
    assert G.delta_e(c["background"], "#fbf9f5") < 4 and G.delta_e(c["primary"], "#7a1f5c") < 8 and G.delta_e(c["text"], "#22202a") < 8
    b = D.BrandStore(tmp_path).put(r["brand"])
    assert D.validate_theme(copy.deepcopy(r["tokens"]))["semantic"] and b["theme"] in D.THEME_IDS


@pytest.mark.parametrize("bg,fg", [("#101010", "#e8e8e8"), ("#ffffff", "#f2f2f2"), ("#808080", "#7a7a7a"), ("#0000ff", "#ff0000")])
def test_cualquier_captura_da_una_marca_legible(bg, fg, tmp_path):
    D.BrandStore(tmp_path).put(V.screenshot_to_craft(lienzo((100, 100, 300, 100, fg), bg=bg))["brand"])


# ── crítico y complementos ──
def test_elegir_critico_por_memoria():
    todos = ["llama3:8b", "qwen3.5:9b", "qwen3-vl:8b", "qwen3.8:27b"]
    assert [V.pick_critic(todos, g)["model"] for g in (48, 12, 8, 4)] == ["qwen3.8:27b", "qwen3-vl:8b", "qwen3.5:9b", None]
    assert V.pick_critic(["qwen3.5:9b"], 48)["model"] == "qwen3.5:9b"
    assert V.pick_critic(["gemma4:e4b"], 48, lambda ms: ms[0]) == {"model": "gemma4:e4b", "tier_gb": None, "reason": "installed", "suggest": "qwen3.8:27b"}


def test_la_critica_se_valida():
    assert V.parse_critique({"score": 7, "issues": [{"mark": 2, "problem": "pequeño", "fix": "sube"}, {"x": 1}]})["issues"] == [{"mark": 2, "problem": "pequeño", "fix": "sube"}]
    for malo in ({"score": 11}, {"score": True}, {}, [], {"score": "8"}):
        with pytest.raises(V.VisionError):
            V.parse_critique(malo)


def _pack(datos, sha=None, size=None, unpack=False):
    f = P.File("m.bin", "https://example.org/m.bin", sha or hashlib.sha256(datos).hexdigest(), len(datos) if size is None else size, unpack)
    return P.Pack("prueba", "vision", "Prueba", "MIT", "x", lambda: (f,))


def _cliente(datos):
    return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=datos)))


def test_complemento_se_comprueba_antes_de_activarse(tmp_path):
    p = _pack(b"hola")
    assert P.status(p, tmp_path)["state"] == "available" and P.path(p, "m.bin", tmp_path) is None
    P.install(p, tmp_path, client=_cliente(b"hola"))
    assert P.path(p, "m.bin", tmp_path).read_bytes() == b"hola"
    P._checked.clear()
    (tmp_path / "vision/prueba/m.bin").write_bytes(b"malo")
    assert P.path(p, "m.bin", tmp_path) is None                                 # cambiado después de instalar
    assert P.remove(p, tmp_path) and P.status(p, tmp_path)["state"] == "available"


@pytest.mark.parametrize("p,envia", [(_pack(b"hola", sha="0" * 64), b"hola"), (_pack(b"hola"), b"hola y mas"), (_pack(b"hola"), b"ho")])
def test_complemento_con_suma_o_tamano_malos_no_se_instala(tmp_path, p, envia):
    with pytest.raises(P.PackError):
        P.install(p, tmp_path, client=_cliente(envia))
    assert P.status(p, tmp_path)["state"] == "available" and not list((tmp_path / "vision").iterdir())


def test_zip_que_se_sale_de_su_carpeta(tmp_path):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("../fuera.txt", "x")
    with pytest.raises(P.PackError, match="ruta"):
        P.install(_pack(b.getvalue(), unpack=True), tmp_path, client=_cliente(b.getvalue()))
    assert not (tmp_path / "fuera.txt").exists() and not (tmp_path / "vision/fuera.txt").exists()


def test_sin_red_no_se_descarga(tmp_path, monkeypatch):
    from app.security import netpolicy
    monkeypatch.setattr(netpolicy.policy, "offline", lambda: True)
    with pytest.raises(netpolicy.OfflineError):
        P.install(_pack(b"hola"), tmp_path)


def test_licencias_que_no_valen_no_se_ofrecen():
    por = {p["id"]: p for p in VP.catalog()}
    assert por["omniparser-v2"]["state"] == "blocked" and "AGPL" in por["omniparser-v2"]["note"]
    assert por["sam3"]["state"] == "manual" and por["rf-detr"]["license"] == "Apache-2.0"
    with pytest.raises(P.PackError):
        P.install(VP.OMNI)
    assert all(p["fallback"] for p in por.values())
    assert set(P._TYPST) == {"darwin-arm64", "darwin-x86_64", "linux-x86_64", "linux-arm64", "win-x86_64"}


def test_doctor_en_cpu():
    d = V.doctor()
    assert d["ok"], d["cpu"]
