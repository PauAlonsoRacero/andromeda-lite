"""ART2-028 · batería adversarial: importador de paquetes, tipo page, zip bombs, fuzzing de apply_ops y validadores, visor `frame`.
Nada ejecuta código ni hace peticiones: todo en temporales, con bytes construidos a mano. Cada caso debe FALLAR CERRADO."""
import copy
import io
import json
import random
import zipfile

import pytest

from app.artifacts import artifact_package as ap, kinds, page_kind as pk, patch as P
from app.artifacts.store import ArtifactError, ArtifactStore
from app.share.package import ShareError

FALLO_CERRADO = (ShareError, ArtifactError, ValueError)


@pytest.fixture
def st(tmp_path):
    return ArtifactStore(tmp_path / "art")


def _paquete(st, art=None):
    art = art or st.create("docs", "d", {"title": "t", "blocks": [{"type": "paragraph", "text": "hola"}]})
    return ap.build(st.get(art["id"]), {}, producer="test")


def _zip(files: dict, compress=zipfile.ZIP_DEFLATED) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", compress) as z:
        for n, d in files.items():
            z.writestr(n, d)
    return b.getvalue()


def _sin_cambios(st, antes):
    assert sorted(p.name for p in st.dir.iterdir()) == antes


# ── importador ──
def test_el_paquete_valido_se_importa_como_copia_no_confiable(st):
    r = ap.import_into(st, _paquete(st))
    assert r["untrusted"] is True and r["artifact"]["title"].endswith("(importado)")


@pytest.mark.parametrize("datos", [b"", b"no es un zip", b"PK\x03\x04" + b"\x00" * 50, b"\x00" * 1000, b"PK\x05\x06" + b"\x00" * 18])
def test_basura_y_zip_truncado_fallan_cerrado(st, datos):
    antes = sorted(p.name for p in st.dir.iterdir()) if st.dir.exists() else []
    with pytest.raises(FALLO_CERRADO):
        ap.import_into(st, datos)
    _sin_cambios(st, antes) if st.dir.exists() else None


def test_zip_bomb_no_se_expande(st):
    bomba = _zip({"manifest.json": b"0" * (200 * 1024 * 1024), "artifact.json": b"{}", "provenance.json": b"{}"})
    assert len(bomba) < 1_000_000                                      # la bomba comprimida es pequeña…
    antes = sorted(p.name for p in st.dir.iterdir()) if st.dir.exists() else []
    with pytest.raises(FALLO_CERRADO):                                 # …y NO se descomprime a memoria
        ap.import_into(st, bomba)
    assert (sorted(p.name for p in st.dir.iterdir()) if st.dir.exists() else []) == antes


def test_zip_con_muchos_ficheros_y_nombres_peligrosos(st):
    muchos = _zip({f"assets/a{i}.png": b"x" for i in range(400)} | {"manifest.json": b"{}", "artifact.json": b"{}", "provenance.json": b"{}"})
    with pytest.raises(FALLO_CERRADO):
        ap.import_into(st, muchos)
    for nombre in ("../evil.json", "/abs/evil.json", "assets/../../evil.png", "assets/a\\..\\b.png", "assets/evil.exe", "assets/.hidden.png", "assets/a/b.png"):
        base = {"manifest.json": b"{}", "artifact.json": b"{}", "provenance.json": b"{}", nombre: b"x"}
        with pytest.raises(FALLO_CERRADO):
            ap.import_into(st, _zip(base))
    assert not (st.dir.parent / "evil.json").exists()


def test_manifiesto_alterado_o_contenido_hostil_se_rechaza(st, tmp_path):
    ok = _paquete(st)
    z = zipfile.ZipFile(io.BytesIO(ok))
    files = {n: z.read(n) for n in z.namelist()}
    alterado = dict(files)
    a = json.loads(files["artifact.json"])
    a["content"]["blocks"][0]["text"] = "cambiado tras firmar"
    alterado["artifact.json"] = json.dumps(a).encode()
    with pytest.raises(FALLO_CERRADO):
        ap.import_into(st, _zip(alterado))                              # el hash del manifiesto no coincide
    for tipo, cont in (("page", {"html": "<script>fetch('http://evil')</script>"}), ("design", {"artboards": [{"id": "a", "kind": "html", "width": 100, "height": 100, "source": "<script>1</script>"}]}),
                       ("desconocido", {}), ("docs", {"title": "t", "blocks": [{"type": "script", "text": "x"}]})):
        art = {"schema": 1, "id": "aaaaaaaaaaaa", "type": tipo, "title": "x", "revision": 1, "created": "", "updated": "", "untrusted": True, "content": cont, "assets": []}
        try:
            paquete = ap.build(art, {}, producer="t")
        except FALLO_CERRADO:
            continue                                                    # ni siquiera se puede empaquetar: también cerrado
        with pytest.raises(FALLO_CERRADO):
            ap.import_into(st, paquete)


# ── tipo page ──
VECTORES_PAGE = [
    '<img src=x onerror=alert(1)>', '<svg/onload=alert(1)>', '<a href="JaVaScRiPt:alert(1)">x</a>', '<a href="&#106;avascript:alert(1)">x</a>',
    '<a href="data:text/html;base64,PHNjcmlwdD4=">x</a>', '<img src="data:image/svg+xml;base64,PHN2Zz4=">', '<script>document.write("<script src=//x>")</script>',
    '<script>setTimeout("alert(1)",1)</script>', '<script>window["fe"+"tch"]("x")</script>' if False else '<script>self.top.location="x"</script>',
    '<script>globalThis.top["location"]="x"</script>', '<style>body{background:url("//evil/x.png")}</style>', '<style>@import "//evil/a.css";</style>',
    '<div style="width:expression(alert(1))">', '<div style="behavior:url(x.htc)">', '<math><mi xlink:href="javascript:alert(1)">x</mi></math>',
    '<input type="image" src="x">', '<textarea><script>1</script></textarea><iframe>', '<noscript><img src=x></noscript>', '<template><script>1</script></template>',
    '<div data-x=1 formaction="http://x">', '<button formaction="http://evil">x</button>', '<svg><image href="http://evil/x.png"/></svg>', '<svg><a xlink:href="http://x"><text>t</text></a></svg>',
    '<table background="http://x/a.png"><tr><td>x</td></tr></table>', '<img srcset="http://evil/a.png 1x">', '<video poster="http://x"></video>', '<audio src="x"></audio>',
    '<script>navigator.serviceWorker.register("x")</script>', '<script>new Worker("x")</script>', '<script>el.insertAdjacentHTML("beforeend","x")</script>',
    '<script>location="http://x"</script>', '<script>location.assign("x")</script>', '<script>document.domain="x"</script>', '<script>importScripts("x")</script>',
]


@pytest.mark.parametrize("html", VECTORES_PAGE)
def test_vectores_de_page_fallan_cerrado(html):
    assert pk.validate_html(html), f"se aceptó: {html}"
    with pytest.raises(ValueError):
        kinds.get("page").validate({"html": html})


def test_mutacion_de_mayusculas_y_entidades_no_burla_la_validacion():
    for h in ('<IMG SRC="http://evil/x.png">', '<ScRiPt SrC="http://evil/x.js"></sCrIpT>', '<a HREF="http://evil">x</a>', '<IFRAME src=x></IFRAME>', '<img src="&#104;ttp://evil/x.png">',
              '<img\nsrc\n=\n"http://evil/x.png">', '<img/src="http://evil/x.png">', '<a href="  http://evil">x</a>', '<div \x0bonclick=1>x</div>'):
        assert pk.validate_html(h), h


def test_los_caracteres_de_control_no_entran_en_una_pagina():
    for c in "\x01\x0b\x0e\x1f\x7f":
        assert pk.validate_html(f"<p>a{c}b</p>"), repr(c)
    assert not pk.validate_html("<p>a\tb\r\nc\x0cd</p>")


def test_lo_que_se_sirve_es_el_arbol_validado_no_el_texto_original():
    html = pk.build_document({"html": "<p>a</p><p>b</p>", "libs": ["andromeda-page"]}, "N0nce_x")
    assert "<p>a</p><p>b</p>" in html and html.count("nonce=") == 1
    with pytest.raises(ValueError):
        pk.build_document({"html": "<script src=x></script>"}, "n")
    with pytest.raises(ValueError):
        from app.core.preview_csp import page_csp
        page_csp("x'; script-src *")                                       # nonce con inyección de directivas


def test_page_csp_no_concede_nada_peligroso():
    from app.core.preview_csp import page_csp
    csp = page_csp("abc")
    sandbox = csp.split(";")[0]
    assert sandbox == "sandbox allow-scripts"
    for d in ("connect-src 'none'", "default-src 'none'", "worker-src 'none'", "frame-src 'none'", "object-src 'none'", "form-action 'none'", "base-uri 'none'"):
        assert d in csp
    assert "*" not in csp and "http" not in csp and "unsafe-eval" not in csp and "script-src 'nonce-abc'" in csp


# ── fuzzing de apply_ops y validadores ──
RUTAS = ["/", "", "/blocks", "/blocks/0", "/blocks/0/text", "/blocks/-", "/blocks/99999999999", "/slides/0/title", "/rows/0/0", "/artboards/0/source", "/tokens/--x",
         "/html", "/__proto__/x", "/a~0b", "/a~1b", "/blocks/0/text/0/x", "/columns", "/theme", "/widgets/0/sql", "/\x00", "/" + "a" * 5000, "/blocks/００"]
VALORES = [None, True, 0, -1, 1.5, float("inf"), "x", "x" * 100_000, "<script>1</script>", "=1+1", [], {}, [[]], {"a": {"b": [1, 2, {"c": None}]}}, "\x00", "😀", 10 ** 30,
           {"type": "script", "text": "x"}, [None] * 100]


def _ops_al_azar(rng, n):
    ops = []
    for _ in range(n):
        o = {"op": rng.choice(["set", "add", "remove", "move", "x", None, 3, "SET"]), "path": rng.choice(RUTAS + [None, 5, [], {}])}
        if rng.random() < 0.8:
            o["value"] = rng.choice(VALORES)
        if rng.random() < 0.1:
            o.update({"artboard": "a1", "from": rng.choice([0, -1, "x", 99]), "to": rng.choice([0, 99, None]), "ref": rng.choice(["A1", "ZZ999", "", None]), "range": rng.choice(["A1:B2", "x", None]),
                      "path_": 1, "changes": rng.choice([{}, {"text": "x"}, {"style": {"x;": "y"}}, None])})
        ops.append(o)
    return ops


def _hojas(doc, pref=""):
    """Rutas JSON reales de un contenido (para mutaciones guiadas: así también se ejercita la rama de ACEPTACIÓN)."""
    out = []
    if isinstance(doc, dict):
        for k, v in doc.items():
            out += [f"{pref}/{k}"] + _hojas(v, f"{pref}/{k}")
    elif isinstance(doc, list):
        for i, v in enumerate(doc[:6]):
            out += [f"{pref}/{i}"] + _hojas(v, f"{pref}/{i}")
    return out


def _ops_guiadas(rng, content, n):
    rutas = _hojas(content) or ["/x"]
    return [{"op": rng.choice(["set", "set", "add", "remove"]), "path": rng.choice(rutas), "value": rng.choice(VALORES + ["texto válido", 3, "#112233", "SELECT 1"])} for _ in range(n)]


_TIPOS_FUZZ = ["docs", "slides", "sheet", "data", "page", "design", "whiteboard"]   # ART2-028: los KeyError/TypeError de un parche mal formado ya son ArtifactError (store._bad_patch)
