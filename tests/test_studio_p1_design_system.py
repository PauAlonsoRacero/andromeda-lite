"""StudioCraft P1: temas W3C, contraste AA, compiladores y BrandKit persistente."""
import copy
import json

import pytest

from app.environments import design_system as D
from app.environments.color import contrast

RAW = {t: json.loads((D.themes_dir() / f"{t}.json").read_text(encoding="utf-8")) for t in D.THEME_IDS}


@pytest.mark.parametrize("tid", D.THEME_IDS)
def test_tema_valido_y_con_tres_capas(tid):
    doc = D.validate_theme(RAW[tid])
    assert doc["$schema"].startswith("https://www.designtokens.org/")
    flat = D.flatten(doc)
    assert {p.split(".")[0] for p in flat} == set(D.LAYERS)
    assert all(isinstance(v, str) for p, (_, v) in flat.items() if p.startswith("component."))      # solo referencias


@pytest.mark.parametrize("tid", D.THEME_IDS)
def test_contraste_aa_en_texto_normal(tid):
    c = D.resolve(tid).colors
    for a, b in D.TEXT_PAIRS:
        assert contrast(c[a], c[b]) >= 4.5, (a, b, contrast(c[a], c[b]))
    assert len(set(D.resolve(tid).charts())) == 6


def test_el_esquema_rechaza_lo_que_no_es_del_estandar():
    casos = []
    d = copy.deepcopy(RAW["tech_slate"])
    d["primitive"]["color"]["teal"]["$value"]["hex"] = "#ffffff"                 # hex y componentes no coinciden
    casos.append(d)
    d = copy.deepcopy(RAW["tech_slate"])
    d["semantic"]["color"]["text"]["$value"] = "{semantic.color.text}"           # circular
    casos.append(d)
    d = copy.deepcopy(RAW["tech_slate"])
    d["semantic"]["color"]["text"]["$value"] = "{component.kpi.value}"           # apunta hacia arriba
    casos.append(d)
    d = copy.deepcopy(RAW["tech_slate"])
    d["semantic"]["color"]["text"]["$value"] = "{primitive.size.8}"              # otro tipo
    casos.append(d)
    d = copy.deepcopy(RAW["tech_slate"])
    d["semantic"]["color"]["muted"]["$value"] = "{primitive.color.slate200}"     # no se lee
    casos.append(d)
    d = copy.deepcopy(RAW["tech_slate"])
    del d["component"]
    casos.append(d)
    for d in casos:
        with pytest.raises(D.DesignSystemError):
            D.validate_theme(d)


@pytest.mark.parametrize("tid", D.THEME_IDS)
def test_el_mismo_color_llega_a_todos_los_formatos(tid):
    st = D.resolve(tid)
    p = st.colors["primary"]
    assert f"--primary:{p}" in D.to_css(st)
    assert f'"primary": rgb("{p}")' in D.to_typst(st)
    assert f".ds-fill-primary{{fill:{p}}}" in D.to_svg_css(st)
    of = D.to_office(st)
    assert of["table"]["header_fill"] == p[1:].upper() and len(of["scheme"]) == 12
    assert all(len(v) == 6 and int(v, 16) >= 0 for v in of["scheme"].values())


def test_design_md_lleva_las_reglas_pedidas():
    t = D.rules()
    for frase in ("35 %", "40 y 60 palabras", "bg-indigo-500", "Muros de texto", "4,5:1"):
        assert frase in t


def test_la_marca_recalcula_lo_que_depende_de_ella():
    st = D.resolve("swiss_minimal", {"name": "Noche", "theme": "swiss_minimal", "colors": {"background": "#101418", "text": "#f5f5f5", "primary": "#ffd166"}})
    assert st.dark and st.colors["on-primary"] == "#111111"
    for a, b in (("text", "surface"), ("muted", "surface"), ("muted", "background"), ("on-primary", "primary")):
        assert contrast(st.colors[a], st.colors[b]) >= 4.5


def test_brandkit_persiste_y_controla_revision(tmp_path):
    s = D.BrandStore(tmp_path)
    b = s.put({"name": "Café Niño", "theme": "editorial_paper", "colors": {"primary": "#0A5"}, "fonts": {"heading": "Georgia"}})
    assert b["id"] == "cafe-nino" and b["colors"]["primary"] == "#00aa55" and b["revision"] == 1
    otra = D.BrandStore(tmp_path)                                               # otra instancia: sale del disco
    assert otra.get("cafe-nino") == b
    b2 = otra.put({"name": "Café Niño", "theme": "tech_slate"}, "cafe-nino", revision=1)
    assert b2["revision"] == 2 and b2["theme"] == "tech_slate"
    with pytest.raises(D.DesignSystemError, match="conflicto"):
        s.put({"name": "x"}, "cafe-nino", revision=1)
    assert s.put({"name": "Café Niño"})["id"] == "cafe-nino-2"
    s.delete("cafe-nino")
    assert [x["id"] for x in s.list()] == ["cafe-nino-2"]


@pytest.mark.parametrize("malo", [
    {"name": ""}, {"name": "x", "theme": "otro"}, {"name": "x", "colors": {"primary": "red"}}, {"name": "x", "colors": {"background": "#ffffff", "text": "#eeeeee"}},
    {"name": "x", "fonts": {"heading": "Comic Sans"}}, {"name": "x", "logo": "https://example.com/l.png"}, {"name": "x", "logo": "data:image/svg+xml;base64,AAAA"}, {"name": "x", "mal": 1}])
def test_marca_no_valida_se_rechaza(malo, tmp_path):
    with pytest.raises(D.DesignSystemError):
        D.BrandStore(tmp_path).put(malo)


@pytest.mark.parametrize("bid", ["../fuera", "a/b", "", "A", ".."])
def test_id_de_marca_confinado(bid, tmp_path):
    with pytest.raises(D.DesignSystemError):
        D.BrandStore(tmp_path).get(bid)


def test_el_estilo_viaja_dentro_del_artefacto():
    st = D.resolve("tech_slate", {"name": "M", "theme": "tech_slate", "colors": {"primary": "#7a1f5c"}, "fonts": {"heading": "Georgia"}})
    otra = D.from_content(D.to_content(st))
    assert otra.colors["primary"] == "#7a1f5c" and otra.fonts["heading"][0] == "Georgia" and otra.theme == "tech_slate"
    assert D.from_content({"primary": "#112233"}) is None
