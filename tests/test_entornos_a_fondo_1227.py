"""1.2 · lo que se pide en un entorno se hace por partes, con nivel, y NADA se guarda sin pasar el control visual.
El modelo es simulado: contesta a cada esquema con contenido plausible; los fallos (rellenos, textos largos, fórmulas rotas) se inyectan a propósito."""
from __future__ import annotations

import asyncio
import io
import json
import re

import pytest

from app.artifacts import gate, kinds
from app.artifacts.gen import GenError, Job, deep, service
from app.artifacts.store import ArtifactStore
from app.environments import consistency_linter as L
from app.environments import density_guard as G

PARRAFO = "La planta consume más energía de lo que factura el turno de noche. Cambiar el contrato baja el coste desde el primer trimestre y no exige parar la línea. "
VACIO = {"docs": "blank", "slides": "blank", "sheet": "vacia"}


class Modelo:
    """Contesta según el esquema. `romper(prompt, respuesta, vez)` permite estropear una respuesta concreta."""

    def __init__(self, romper=None):
        self.romper, self.vistos = romper, []

    async def __call__(self, msgs, tokens, fmt=None, temperature=0.4, **_kw):
        p = msgs[-1]["content"]
        self.vistos.append(p)
        r = self._contesta(p, fmt)
        if self.romper:
            r = self.romper(p, r, len(self.vistos)) or r
        return {"text": r if isinstance(r, str) else json.dumps(r, ensure_ascii=False), "truncated": False}

    def _contesta(self, p, fmt):
        if fmt is None:
            partes = [PARRAFO * 2, "\n\n" + PARRAFO * 2]
            if "tabla en Markdown" in p:
                partes.append("\n\n| Partida | Euros |\n|---|---|\n| Placas | 12000 |\n| Montaje | 4000 |\n| Permisos | 900 |")
            if "lista de 3 a 6" in p:
                partes.append("\n\n- **Coste.** baja un tercio\n- **Plazo.** seis meses\n- **Riesgo.** acotado")
            if "nota destacada" in p:
                partes.append("\n\n> La ayuda caduca en marzo.")
            return "".join(partes)
        props = fmt["properties"]
        if "slides" in props:
            lays = ["title", "bullets", "kpi", "chart", "two_columns", "timeline", "cards", "table", "bullets", "cards"]
            return {"title": "Energía propia", "subtitle": "Plan para el comité", "theme": "ocean_brief", "color": "", "lang": "es", "slides": [{"layout": x, "title": f"Idea {i}", "idea": f"Desarrollo {i}"} for i, x in enumerate(lays, 1)]}
        if "sections" in props:
            return {"title": "Informe de energía", "subtitle": "Qué cambia y cuánto cuesta", "theme": "forest_report", "color": "", "lang": "es",
                    "sections": [{"title": t, "brief": "Explica " + t, "parts": []} for t in ("Resumen", "Situación", "Propuesta", "Costes", "Calendario", "Conclusiones")]}
        if "tables" in props:
            return {"title": "Presupuesto", "theme": "ocean_brief", "color": "", "lang": "es", "assumptions": [{"name": "IVA", "value": 21, "unit": "%", "note": "general"}],
                    "tables": [{"name": "Gastos", "purpose": "Lo que se compra", "columns": [{"name": "Concepto", "type": "text", "formula": ""}, {"name": "Unidades", "type": "number", "formula": ""},
                                {"name": "Precio", "type": "currency", "formula": ""}, {"name": "Total", "type": "currency", "formula": "={Unidades}*{Precio}*(1+[IVA])"}]}]}
        if "rows" in props and "header" not in props:
            return {"rows": [[f"Concepto {i}", i, i * 10.5] for i in range(1, 9)]}
        if "categories" in props and "bullets" not in props:
            return {"title": "Consumo", "kind": "bar", "categories": ["A", "B", "C"], "series": [{"name": "MWh", "values": [3, 2, 1]}]}
        if any(re.fullmatch(r"d\d+", k) for k in props):
            return {k: self.vista(v["properties"], k) for k, v in props.items()}
        if "issues" in props:
            return {"issues": []}
        return self.vista(props, "x")

    @staticmethod
    def vista(q, k):
        d = {"title": f"El gasto baja un tercio en {k}", "notes": "Aquí se cuenta el detalle de la medida. Se apoya en el consumo real."}
        if "cards" in q:
            d["cards"] = [{"title": t, "text": "Baja el coste sin parar la línea"} for t in ("Coste", "Plazo", "Riesgo")]
        if "bullets" in q:
            d["bullets"] = ["Coste: baja desde el primer trimestre", "Plazo: seis meses de obra", "Riesgo: acotado por contrato"]
        if "left" in q:
            d.update(left_title="Hoy", left=["Contrato fijo", "Sin control"], right_title="Mañana", right=["Energía propia", "Control por hora"])
        if "kpis" in q:
            d["kpis"] = [{"value": v, "label": x, "delta": "en un año"} for v, x in (("30 %", "Ahorro"), ("6", "Meses"), ("4", "Años de retorno"))]
        if "steps" in q:
            d["steps"] = [{"when": f"Mes {i}", "title": f"Fase {i}", "text": "Se cierra con acta"} for i in (1, 3, 6)]
        if "header" in q:
            d.update(header=["Opción", "Coste", "Plazo"], rows=[["Compra", "12.000 €", "6 meses"], ["Alquiler", "300 €", "2 meses"], ["Nada", "0 €", "-"]])
        if "categories" in q:
            d.update(kind="bar", categories=["2023", "2024", "2025"], series=[{"name": "MWh", "values": [90, 80, 60]}])
        return d


def crear(tmp_path, kind, ask, modelo, contenido=None, see=None, **body):
    st = ArtifactStore(tmp_path / "s")
    a = st.create(kind, "Sin título", contenido or kinds.get(kind).templates[VACIO[kind]])

    async def va():
        return [e async for e in service.stream(st, a, service.parse_body(a, {"ask": ask, "rename": True, **body}), modelo, 20_000, str, see)]
    ev = asyncio.run(va())
    return st, st.get(a["id"]), ev


# ── nivel ──
def test_una_presentacion_sale_entera_variada_con_notas_y_se_ve_mientras_se_hace(tmp_path):
    st, a, ev = crear(tmp_path, "slides", "Presentación sobre energía solar para el comité", Modelo())
    assert ev[-1]["type"] == "done", ev[-1]
    sl = a["content"]["slides"]
    assert 10 <= len(sl) <= 15 and len({s["layout"] for s in sl}) >= 6
    assert sl[0]["layout"] == "title" and any(s["layout"] == "agenda" for s in sl)
    assert sum(bool(s.get("notes")) for s in sl) >= 7
    assert a["content"]["theme"]["master"] == "plain" and a["content"]["theme"]["system"] == "ocean_brief"
    partes = [e for e in ev if e["type"] == "artifact.section_ready"]
    assert len(partes) >= 10 and partes[-1]["done"] == partes[-1]["total"] and all(e["svg"].startswith("<svg") for e in partes)
    from pptx import Presentation
    data, _, _ = kinds.get("slides").export(a, "pptx", st.folder(a["id"]))
    p = Presentation(io.BytesIO(data))
    assert len(p.slides) == len(sl) and any(s.has_notes_slide and "detalle" in s.notes_slide.notes_text_frame.text for s in p.slides)


def test_un_documento_sale_con_portada_indice_y_varias_piezas(tmp_path):
    st, a, ev = crear(tmp_path, "docs", "Informe sobre energía solar en una pyme", Modelo())
    assert ev[-1]["type"] == "done", ev[-1]
    c = a["content"]
    assert c["cover"] and {"heading", "paragraph", "table", "list", "callout"} <= {b["type"] for b in c["blocks"]}
    assert sum(b["type"] == "heading" for b in c["blocks"]) == 6
    from docx import Document
    data, _, _ = kinds.get("docs").export(a, "docx", st.folder(a["id"]))
    d = Document(io.BytesIO(data))
    assert d.tables and "TOC" in d.element.xml


def test_un_libro_sale_con_resumen_datos_supuestos_y_formulas_vivas(tmp_path):
    st, a, ev = crear(tmp_path, "sheet", "Presupuesto de la instalación", Modelo())
    assert ev[-1]["type"] == "done", ev[-1]
    hojas = a["content"]["sheets"]
    assert len(hojas) == 3
    planas = [v for h in hojas for r in h["rows"] for v in r if isinstance(v, str) and v.startswith("=")]
    assert len(planas) > 8 and any("!$B$" in f for f in planas)
    from openpyxl import load_workbook
    data, _, _ = kinds.get("sheet").export(a, "xlsx", st.folder(a["id"]))
    wb = load_workbook(io.BytesIO(data))
    assert len(wb.sheetnames) == 3 and "#REF!" not in str([[c.value for c in r] for ws in wb for r in ws])


@pytest.mark.parametrize("ask, si", [("Hazme una presentación de ventas", True), ("Presentación de 3 diapositivas", False), ("Una presentación corta", False), ("Presentación de 12 diapositivas", True)])
def test_lo_corto_sigue_siendo_corto(ask, si):
    assert deep.applies(Job("slides", "create", ask, {"slides": []}, "", limit=9000)) is si
    assert not deep.applies(Job("docs", "create", "Escribe una carta de renuncia", {"blocks": []}, "", limit=9000))


def test_el_numero_de_diapositivas_pedido_se_respeta(tmp_path):
    def diez(_p, r, _n):
        return r
    _, a, ev = crear(tmp_path, "slides", "Presentación de 10 diapositivas sobre energía", Modelo(diez))
    assert ev[-1]["type"] == "done" and len(a["content"]["slides"]) == 10


# ── control antes de entregar ──
@pytest.mark.parametrize("kind, ask", [("slides", "Presentación sobre energía"), ("docs", "Informe de energía"), ("sheet", "Presupuesto de obra")])
def test_ninguna_creacion_se_guarda_sin_sello(tmp_path, kind, ask, monkeypatch):
    orden = []
    real, guarda = gate.run, service._save

    async def espia(*a, **k):
        orden.append("control")
        return await real(*a, **k)
    monkeypatch.setattr(gate, "run", espia)
    monkeypatch.setattr(service, "_save", lambda *a: (orden.append("guardar"), guarda(*a))[1])
    _, _, ev = crear(tmp_path, kind, ask, Modelo())
    assert orden == ["control", "guardar"]
    sello = next(e for e in ev if e["type"] == "artifact.verified")
    assert sello["ok"] and sello["pages"] >= 1 and ev[-1]["check"]["pages"] == sello["pages"]
    assert ev.index(sello) < len(ev) - 1


def test_un_defecto_en_una_diapositiva_se_corrige_solo_ahi(tmp_path):
    def rompe(p, r, _n):
        if isinstance(r, dict) and "d5" in r and "Corrige" not in p:
            r["d5"]["title"] = "Ahorro de XX% en el primer año"
        return r
    m = Modelo(rompe)
    _, a, ev = crear(tmp_path, "slides", "Presentación sobre energía", m)
    arreglos = [p for p in m.vistos if p.startswith("Corrige SOLO")]
    assert len(arreglos) == 1 and "XX" in arreglos[0]
    assert "XX%" not in json.dumps(a["content"]) and ev[-1]["check"]["fixed"] == 1 and ev[-1]["check"]["ok"]
    assert any(e.get("phase") == "polishing" for e in ev)


def test_si_el_modelo_no_corrige_el_relleno_se_quita_igualmente(tmp_path):
    def terco(_p, r, _n):
        if isinstance(r, dict) and "d5" in r:
            r["d5"]["notes"] = "El dato bueno se queda. TODO: completar con ventas."
        if isinstance(r, dict) and r.get("title", "").endswith("en x"):
            r["notes"] = "TODO: completar"
        return r
    _, a, ev = crear(tmp_path, "slides", "Presentación sobre energía", Modelo(terco))
    t = json.dumps(a["content"], ensure_ascii=False)
    assert ev[-1]["type"] == "done" and "TODO" not in t and "dato bueno" in t


def test_una_edicion_no_toca_ni_reprocha_lo_que_ya_estaba(tmp_path):
    from app.artifacts.gen.text import slide
    base = {**kinds.get("slides").templates["blank"], "slides": [slide({"layout": "bullets", "title": "Lorem ipsum dolor", "bullets": ["uno", "dos"]}), slide({"layout": "bullets", "title": "Dos", "bullets": ["a", "b"]})]}
    st = ArtifactStore(tmp_path / "s")
    a = st.create("slides", "T", base)
    nuevo = json.loads(json.dumps(a["content"]))
    nuevo["slides"][1]["title"] = "Segundo"
    m = Modelo()
    c, sello = asyncio.run(gate.run(st, a, nuevo, call=m, ask="cambia el título de la segunda"))
    assert not m.vistos and c["slides"][0]["title"] == "Lorem ipsum dolor" and sello["fixed"] == 0


def test_una_plantilla_pedida_conserva_sus_huecos(tmp_path):
    _, a, _ = crear(tmp_path, "slides", "Haz una plantilla de presentación de ventas con huecos para rellenar",
                    Modelo(lambda p, r, n: ({**r, "d5": {**r["d5"], "title": "Ventas: XX%"}} if isinstance(r, dict) and "d5" in r else r)))
    assert "XX%" in json.dumps(a["content"])


def test_con_un_modelo_que_ve_se_mira_la_hoja_de_contactos_una_vez(tmp_path):
    vistas = []

    async def see(msgs, tokens, schema, temperature):
        vistas.append(msgs)
        return {"text": json.dumps({"issues": [{"n": 3, "problem": "casi vacía", "fix": "añade contenido"}]})}
    m = Modelo()
    _, _, ev = crear(tmp_path, "slides", "Presentación sobre energía", m, see=see)
    assert len(vistas) == 1 and vistas[0][0]["images"] and ev[-1]["check"]["seen"] >= 10
    assert any("casi vacía" in p for p in m.vistos)


def test_sin_con_que_dibujar_se_entrega_y_se_dice(tmp_path, monkeypatch):
    monkeypatch.setattr(gate.visual, "views", lambda *_a: (_ for _ in ()).throw(RuntimeError("sin complemento")))
    _, a, ev = crear(tmp_path, "docs", "Informe de energía", Modelo())
    assert ev[-1]["type"] == "done" and ev[-1]["check"]["pages"] == 0 and a["content"]["blocks"]


def test_si_el_plan_no_sale_se_intenta_la_peticion_unica(tmp_path):
    def sin_plan(p, r, n):
        return "No sé hacer planes" if n <= deep.ATTEMPTS else "# Energía\n\n" + PARRAFO * 4
    _, a, ev = crear(tmp_path, "docs", "Informe de energía", Modelo(sin_plan))
    assert ev[-1]["type"] == "done" and a["title"] == "Energía"


def test_un_motor_caido_no_se_disfraza_de_plan_fallido(tmp_path):
    async def cae(*_a, **_k):
        raise GenError("engine_down", "sin motor")
    _, a, ev = crear(tmp_path, "docs", "Informe de energía", cae)
    assert ev[-1] == {"type": "error", "code": "engine_down", "detail": "sin motor"} and a["revision"] == 1


# ── densidad y coherencia ──
def test_una_diapositiva_con_demasiado_texto_se_parte_y_guarda_todo():
    s = {"layout": "bullets", "title": "Largo", "bullets": [f"Punto {i}: " + "palabra " * 9 + "corta, " + "palabra " * 6 for i in range(8)]}
    fuera = G.slides([s])
    assert len(fuera) >= 2 and all(G.visible(x) <= 60 for x in fuera)


@pytest.mark.parametrize("t, malo", [("Lorem ipsum dolor", True), ("Crece un XX% al año", True), ("Fecha: TBD", True), ("TODO: revisar", True), ("[insertar nombre]", True),
                                     ("Todo el equipo participa", False), ("El siglo XX cambió todo", False), ("Método ágil", False)])
def test_los_rellenos_se_detectan_sin_falsos_positivos(t, malo):
    assert bool(L.placeholders(t)) is malo


def test_la_hoja_de_contactos_junta_todas_en_cuatro_columnas():
    from PIL import Image

    from app.environments.artifact_renderer import build_contact_sheet
    h = build_contact_sheet([Image.new("RGB", (320, 180), "#ffffff")] * 10, cols=4)
    w = (1600 - 14 * 5) // 4
    assert h.width == 1600 and h.height == 3 * (round(180 * w / 320) + round(w * 0.075) + 14) + 14


def test_idea_y_explicacion_en_dos_lineas_no_es_perdida_pero_un_texto_que_falta_si():
    from app.artifacts.export_fidelity import missing_texts
    assert missing_texts(["Coste: baja un tercio"], "Coste\nBaja un tercio") == []
    assert missing_texts(["Coste: baja un tercio"], "Coste\nBaja un cuarto") == ["Coste: baja un tercio"]


# ── ámbito de las skills ──
def test_cada_entorno_ve_solo_las_globales_y_las_suyas(tmp_path):
    from app.skills import spec
    from app.skills.loader import SkillRegistry
    from app.skills.router import route
    for n, sc in (("notas-tesoreria", "env:docs"), ("diapos-tesoreria", "env:slides"), ("repaso-gramatica", "")):
        d = tmp_path / n
        d.mkdir()
        tema = "repaso gramatical ortografía acentos puntuación" if not sc else f"previsión tesorería trimestral cobros pagos {n}"
        (d / "SKILL.md").write_text(f"---\nname: {n}\ndescription: Prepara {tema}. Úsala al pedir {tema}.\n" + (f"scope: {sc}\n" if sc else "") + "---\nPasos.\n", encoding="utf-8")
    reg = SkillRegistry(tmp_path)
    ids = lambda ask, sc: [s.id for s in route(reg, ask, scope=sc).selected]      # noqa: E731
    ask = "previsión de tesorería trimestral con cobros y pagos"
    assert ids(ask, "env:docs") == ["notas-tesoreria"] and ids(ask, "env:slides") == ["diapos-tesoreria"] and ids(ask, "global") == []
    assert ids("repaso gramatical de ortografía y acentos", "env:sheets") == ["repaso-gramatica"]
    assert "tesoreria" not in reg.metadata_block()[0]
    assert not spec.parse_text("---\nname: x\ndescription: Prueba de algo\nscope: env:otro\n---\nx", "x").ok


def test_una_diapositiva_que_no_sale_se_pide_sola_y_las_demas_no_se_pierden(tmp_path):
    def rompe(p, r, _n):
        if isinstance(r, dict) and "d9" in r and "header" in r["d9"]:
            r["d9"]["rows"] = [["a", "N/A", "N/A"], ["b", "-", "N/A"], ["c", "1", ""]]
        return r
    _, a, ev = crear(tmp_path, "slides", "Presentación sobre energía", Modelo(rompe))
    sl = a["content"]["slides"]
    assert ev[-1]["type"] == "done" and "N/A" not in json.dumps(sl)
    assert [s["layout"] for s in sl].count("section") == 0 and len(sl) >= 10


def test_no_se_repite_el_rotulo_dentro_del_texto():
    from app.artifacts.gen.text import slide
    s = slide({"layout": "timeline", "title": "Fases", "steps": [{"when": "Marzo", "title": "Firma", "text": "Marzo: se firma el contrato"}, {"when": "Mayo", "title": "Obra", "text": "Ojo: dos semanas"}]})
    assert [x["text"] for x in s["steps"]] == ["Se firma el contrato", "Ojo: dos semanas"]
    s = slide({"layout": "two_columns", "title": "T", "left_title": "Hoy", "left": ["Hoy:", "Coste variable"], "right_title": "Mañana", "right": ["Coste fijo"]})
    assert s["left"] == ["Coste variable"]


def test_acortar_no_deja_frases_a_medias():
    t = "Asumimos costes variables crecientes cada mes que dependen del mercado energético internacional sin ningún control"
    s = G.fit_slide({"layout": "bullets", "title": "T", "bullets": [t] * 5})
    assert all("…" not in b for b in s["bullets"])


@pytest.mark.parametrize("trozos,cortado", [(['{"a": "Estable', *[" " * 40] * 30], True), (['{\n    "a": [\n' + " " * 60 + '"x"', "\n" * 30, "]}"], False)])
def test_un_modelo_atascado_en_espacios_no_agota_el_tope(monkeypatch, trozos, cortado):
    from types import SimpleNamespace

    from app.artifacts import env_llm
    vistos = []

    def local_chat(*_a, **_k):
        async def chat(_m, opts):
            for t in trozos:
                vistos.append(t)
                opts["on_delta"](t)
            return SimpleNamespace(content="".join(trozos), usage={})
        return chat

    async def ctx(*_a, **_k):
        return 8192
    monkeypatch.setattr("app.providers.gateway.local_chat", local_chat)
    monkeypatch.setattr(env_llm, "context_tokens", ctx)
    r = asyncio.run(env_llm.run("http://127.0.0.1:9", "m", [{"role": "user", "content": "x"}], 100, fmt={"type": "object"}))
    assert r["truncated"] is cortado
    assert (len(vistos) < len(trozos)) is cortado
    assert r["text"].startswith("{") and (cortado or r["text"].endswith("]}"))


@pytest.mark.parametrize("modelo,piensa", [("huggingface.co/unsloth/gemma-4-E4B-it-GGUF:Q4_K_M", False), ("llama3.2:3b", False), ("qwen3:8b", False), ("gpt-oss:20b", "low")])
def test_los_entornos_no_gastan_el_tope_en_razonar(monkeypatch, modelo, piensa):
    """Un Gemma 4 en GGUF razona aunque Ollama no lo declare: el plan de un informe agotaba 10 minutos sin escribir nada."""
    from types import SimpleNamespace

    from app.artifacts import env_llm
    from app.providers.inference_backend import OllamaBackend
    visto = {}

    async def chat(self, msgs, opts):
        visto.update(self.build_chat_body(msgs, opts))
        return SimpleNamespace(content="{}", usage={})

    async def ctx(*_a, **_k):
        return 8192
    monkeypatch.setattr(OllamaBackend, "chat", chat)
    monkeypatch.setattr(env_llm, "context_tokens", ctx)
    asyncio.run(env_llm.run("http://127.0.0.1:9", modelo, [{"role": "user", "content": "x"}], 100))
    assert visto["think"] == piensa


def test_las_ideas_en_negrita_seguidas_son_una_lista_y_no_un_parrafo():
    t = "Intro.\n\n**Horario.** De diez a dos.\n**Seguridad.** VPN para todos.\n\n**Suelta.** Una sola línea."
    bs = deep.blocks_from(deep._ideas_sueltas(t), "Plan")
    assert [b["type"] for b in bs] == ["paragraph", "list", "paragraph"] and len(bs[1]["items"]) == 2


@pytest.mark.parametrize("ask,avisa", [("Informe de energía", True), ("Informe de energía: el ahorro es del 30 % y cuesta 12.000 €", False)])
def test_un_informe_dice_que_las_cifras_inventadas_son_orientativas(tmp_path, ask, avisa):
    import app.artifacts.gen.deep as d
    texto = ("El ahorro llega al 30 % y la obra cuesta 12.000 € en 2026. " * 8).strip()

    async def call(msgs, tokens, fmt=None, temperature=0.3, **_k):
        if fmt and "sections" in fmt.get("properties", {}):
            return {"text": json.dumps({"title": "Energía", "subtitle": "s", "theme": "ocean_brief", "color": "", "lang": "es",
                                        "sections": [{"title": f"Parte {k}", "brief": "b", "parts": []} for k in range(6)]}), "truncated": False}
        return {"text": texto, "truncated": False}
    a = ArtifactStore(tmp_path).create("docs", "Sin título", kinds.get("docs").templates["blank"])
    job = Job(kind="docs", mode="create", ask=ask, content=a["content"])
    r = asyncio.run(d.docs(job, call, lambda *_a, **_k: None, lambda *_a: None))
    assert (d._REVISA["es"] in [b.get("text") for b in r.content["blocks"]]) is avisa
