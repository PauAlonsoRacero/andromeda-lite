"""P28: el HTML pasa el comprobador, sin URLs externas, y un <script> del encargo sale escapado; revisión UNA vez."""
import asyncio
import json

import pytest

from app.core.webgen import build
from app.core.webgen.spec import WEB_SPEC
from app.core.docgen.schemas import validate


def spec(**kw):
    s = {"brief": "Web de una academia <script>alert(1)</script>", "audiencia": "estudiantes de FP",
         "tokens": {"paleta": [{"nombre": "fondo", "hex": "#ffffff"}, {"nombre": "texto", "hex": "#1f2937"},
                               {"nombre": "primario", "hex": "#1d4ed8"}, {"nombre": "suave", "hex": "#f3f4f6"}],
                    "tipografia": {"titulos": "Inter", "cuerpo": "Inter", "escala": 1.25}, "espaciado": 1},
         "layout": {"concepto": "limpio", "wireframe_ascii": "[hero]\n[cards]", "alineacion": "centro"},
         "paginas": [{"ruta": "index.html", "titulo": "Academia", "secciones": [
             {"componente": "header", "contenido": {"marca": "Academia", "enlaces": [{"href": "#cursos", "texto": "Cursos"},
                                                                                    {"href": "javascript:alert(1)", "texto": "mal"}]}},
             {"componente": "hero", "contenido": {"titulo": "Aprende <b>ASIR</b>", "subtitulo": "<script>alert(2)</script>"}},
             {"componente": "cards", "contenido": {"titulo": "Cursos", "items": [{"titulo": "Redes", "texto": "Subredes"}]}},
             {"componente": "text", "contenido": {"titulo": "Foto", "texto": "x", "imagen": "https://cdn.x/a.png"}},
             {"componente": "form", "contenido": {"titulo": "Contacto", "campos": [{"etiqueta": "Email", "nombre": "email", "tipo": "email"}]}},
             {"componente": "footer", "contenido": {"texto": "© 2026"}}]}],
         "accesibilidad": {"lang": "es"}}
    s.update(kw)
    return s


def test_esquema():
    assert validate(spec(), WEB_SPEC) == []
    assert validate(spec(tokens={"paleta": [{"nombre": "x", "hex": "rojo"}], "tipografia": {}}), WEB_SPEC)


def test_render_pasa_el_comprobador_y_escapa(tmp_path):
    files = build.render(spec(), tmp_path)
    assert {p.name for p in files} == {"index.html", "styles.css", "script.js"}
    h = (tmp_path / "index.html").read_text()
    assert "<script>alert" not in h and "&lt;script&gt;alert(2)" in h and "&lt;b&gt;ASIR" in h
    assert "javascript:" not in h and "https://" not in h and 'src="script.js"' in h
    assert build.check(tmp_path, spec()) == []


def test_comprobador_detecta_fallos(tmp_path):
    (tmp_path / "index.html").write_text('<html><body><h1>a</h1><h1>b</h1><h4>c</h4><img src="a.png">'
                                         '<script src="https://cdn.x/y.js"></script></body></html>')
    (tmp_path / "styles.css").write_text("body{}")
    probs = " | ".join(build.check(tmp_path))
    for f in ("lang", "viewport", "un h1", "jerarquía", "sin alt", "externo", "focus-visible", "reduced-motion"):
        assert f in probs, f


def test_contraste_insuficiente(tmp_path):
    s = spec()
    s["tokens"]["paleta"][1]["hex"] = "#cccccc"
    build.render(s, tmp_path)
    assert any("contraste texto/fondo" in p for p in build.check(tmp_path, s))


def test_revision_se_aplica_una_vez_y_solo_si_sigue_valida():
    async def modelo(msgs, opts):
        return {"content": json.dumps({"genericos": ["«Bienvenido a nuestra web» es relleno"], "cambios": [
            {"ruta": "paginas.0.secciones.1.contenido.titulo", "valor": "FP de ASIR en Badalona"},
            {"ruta": "accesibilidad.lang", "valor": "no-válido"}]})}
    nuevo, rev = asyncio.run(build.review(spec(), "academia", modelo))
    assert nuevo["paginas"][0]["secciones"][1]["contenido"]["titulo"] == "FP de ASIR en Badalona"
    assert nuevo["accesibilidad"]["lang"] == "es" and rev["aplicados"] == 1


def test_spec_invalido_no_se_renderiza(tmp_path):
    with pytest.raises(ValueError):
        build.render({"brief": "x"}, tmp_path)


def test_flujo_completo_plan_revision_construccion(tmp_path):
    respuestas = iter([json.dumps(spec()), json.dumps({"genericos": [], "cambios": []})])

    async def modelo(msgs, opts):
        return {"content": next(respuestas)}
    r = asyncio.run(build.generate(modelo, "web de la academia", tmp_path))
    assert r["ok"] and r["problems"] == [] and (tmp_path / "index.html").exists()
