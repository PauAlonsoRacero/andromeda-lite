"""E11 · el panel «Crear»: resumen a dos voces, piezas interactivas y bocetos, con el modelo, las voces y la visión simulados."""
from __future__ import annotations

import asyncio
import base64
import io
import json
import math
import struct
import sys
import wave
from pathlib import Path

import pytest

from app.artifacts import page_kind
from app.artifacts.store import ArtifactStore
from app.control_plane import studio_panel as C
from app.control_plane.studio import _ask
from app.environments import design_system as D
from app.environments import studio_panel as P
from app.media import duo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_environments_e2e import entorno  # noqa: E402, F401

ST = D.resolve("ocean_brief")
TEXTO = ("La nave gasta 48.200 euros al año en luz. Con 320 placas la factura bajaría un 41 %, según el estudio de la ingeniería. La inversión es de 126.000 euros y las ayudas "
         "cierran en junio. El tejado aguanta el peso y la instalación dura tres semanas, sin parar la producción. El riesgo principal es que la compañía tarde en dar el permiso.")


def tono(hz: int = 220, s: float = 0.3, rate: int = 16000, ch: int = 1) -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * hz * i / rate))) * ch for i in range(int(rate * s))))
    return b.getvalue()


class Guion:
    """El modelo: contesta lo que toca por orden y apunta lo que le piden."""

    def __init__(self, *r):
        self.r, self.pide = list(r), []

    async def __call__(self, msgs, tokens, schema, temperature):
        self.pide.append(msgs)
        return {"text": json.dumps(self.r.pop(0) if len(self.r) > 1 else self.r[0], ensure_ascii=False), "truncated": False}

    async def ask(self, *a):
        return await _ask(self, *a)


TURNOS = [{"who": "A", "text": "La nave gasta 48.200 euros al año en luz."}, {"who": "B", "text": "¿Y con las placas?"},
          {"who": "A", "text": "La factura baja un 41 %. Las ayudas cierran en junio."}, {"who": "B", "text": "Entonces hay que pedir el permiso ya."}]


# ── resumen hablado ──
def test_el_resumen_habla_a_dos_voces_y_dice_cuando_empieza_cada_turno():
    dichos, pasos = [], []
    g = Guion({"title": "Placas", "turns": TURNOS})
    b = asyncio.run(P.generate_audio_briefing(g.ask, TEXTO, speak=lambda q, t: dichos.append((q, t)) or tono(220 if q == "A" else 330), join=duo.join, progress=lambda *a: pasos.append(a)))
    assert [q for q, _ in dichos] == ["A", "B", "A", "B"] and pasos[-1] == ("voice", 3, 4) and b.dropped == 0
    assert b.starts[0] == 0 and b.starts == sorted(b.starts) and len(b.starts) == 4 and b.seconds == pytest.approx(4 * (0.3 + duo.GAP_S), abs=0.05)
    with wave.open(io.BytesIO(b.wav)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, duo.RATE)


def test_una_cifra_inventada_se_pide_otra_vez_y_si_insiste_no_se_dice():
    malo = {"title": "Placas", "turns": [*TURNOS, {"who": "A", "text": "Ahorras 99.000 euros. El tejado aguanta."}]}
    g = Guion(malo, malo)
    b = asyncio.run(P.generate_audio_briefing(g.ask, TEXTO))
    assert "99.000" in g.pide[1][-1]["content"] and b.dropped == 1
    dicho = " ".join(t["text"] for t in b.turns)
    assert "99.000" not in dicho and "El tejado aguanta." in dicho and b.wav == b""


def test_sin_voces_queda_el_guion_y_el_motor_no_se_llama():
    b = asyncio.run(P.generate_audio_briefing(Guion({"title": "", "turns": TURNOS}).ask, TEXTO, lang="xx", minutes=99))
    assert b.title and b.lang == "en" and len(b.turns) == 4 and not b.starts


@pytest.mark.parametrize("hz,ch", [(16000, 1), (44100, 2), (22050, 1)])
def test_los_audios_se_unen_aunque_vengan_a_otra_velocidad(hz, ch):
    wav, inicios = duo.join([tono(rate=hz, ch=ch), tono()], gap=0.1)
    assert inicios == [0.0, pytest.approx(0.4, abs=0.02)] and P.wav_seconds(wav) == pytest.approx(0.8, abs=0.03)
    with pytest.raises(duo.DuoError):
        duo.join([b"RIFFxx"])


def test_se_eligen_dos_voces_distintas_del_idioma_y_ninguna_de_broma():
    lista = ("Albert              en_US    # Hello\nMónica              es_ES    # Hola\nPaulina             es_MX    # Hola\nEddy (Español (España)) es_ES    # Hola\n"
             "Mónica (Enhanced)   es_ES    # Hola\nMontse              ca_ES    # Hola\nSamantha            en_US    # Hello\nYue (Premium)       zh_CN    # 你好\n")
    assert duo.parse_say(lista, "es") == ["Mónica (Enhanced)", "Paulina"] and duo.parse_say(lista, "en") == ["Samantha"] and duo.parse_say(lista, "zh") == ["Yue (Premium)"]


def test_con_una_sola_voz_la_segunda_persona_suena_distinta(tmp_path, monkeypatch):
    monkeypatch.setattr(duo, "system_voices", lambda _l: [duo.Voice("say", "Montse")])
    a, b = duo.pair(tmp_path, "ca")
    assert a.pitch == 1 and b.pitch == duo.SHIFT and a.id == b.id
    monkeypatch.setattr(duo, "speak", lambda _d, _v, _t: tono(rate=duo.RATE))
    di, motor = duo.voices_for(tmp_path, "ca")
    assert motor == "say" and P.wav_seconds(di("B", "hola")) > P.wav_seconds(di("A", "hola"))
    monkeypatch.setattr(duo, "system_voices", lambda _l: [])
    assert duo.voices_for(tmp_path, "ca") is None


@pytest.mark.parametrize("motor,sistema", [("say", "darwin"), ("sapi", "win32"), ("espeak", "linux")])
def test_el_texto_no_entra_en_la_orden_ni_salen_secretos(tmp_path, monkeypatch, motor, sistema):
    visto = {}

    def corre(cmd, **k):
        visto.update(cmd=cmd, env=k["env"])
        destino = k["env"].get("ANDROMEDA_DUO_OUT") or cmd[cmd.index("-o" if motor == "say" else "-w") + 1]
        Path(destino).write_bytes(tono())
        return type("R", (), {"returncode": 0, "stdout": b"", "stderr": b""})
    monkeypatch.setenv("MI_API_KEY", "secreto")
    monkeypatch.setattr(duo.shutil, "which", lambda n: "/bin/" + n)
    monkeypatch.setattr(duo.subprocess, "run", corre)
    malo = "hola'; rm -rf / #"
    assert duo.speak(tmp_path, duo.Voice(motor, "Voz"), malo)[:4] == b"RIFF"
    assert malo not in " ".join(visto["cmd"]) and "MI_API_KEY" not in visto["env"]


# ── fórmulas ──
@pytest.mark.parametrize("f,v", [("a+b*2", 16), ("(a+b)*2", 20), ("-a^2", -16), ("2^3^2", 512), ("if(a>b, 1, round(b/a, 1))", 1.5), ("min(a,b)-max(1,2)", 2), ("a*b/100", .24), ("=sqrt(a)", 2)])
def test_las_formulas_se_calculan_sin_evaluar_texto(f, v):
    assert P.evaluate(P.parse_formula(f, {"a", "b"}), {"a": 4, "b": 6}) == pytest.approx(v)


@pytest.mark.parametrize("f", ["", "a+", "c*2", "__import__('os')", "a.b", "exec(a)", "a b", "(a", "min()", "a;b", "(" * 40 + "a" + ")" * 40])
def test_una_formula_rara_no_pasa(f):
    with pytest.raises(P.PanelError):
        P.parse_formula(f, {"a", "b"})


# ── piezas ──
CALC = {"title": "Ahorro", "intro": "Cuánto se ahorra.", "inputs": [{"id": "gasto", "label": "Gasto al año", "value": 48200, "min": 0, "max": 100000, "step": 100, "unit": "€"}, {"id": "pct", "label": "Bajada", "value": 41, "min": 0, "max": 100, "step": 1, "unit": "%"},
                                                                    {"id": "sobra", "label": "No se usa", "value": 7, "min": 0, "max": 9, "step": 1, "unit": ""}],
        "outputs": [{"label": "Ahorro al año", "formula": "gasto*pct/100", "unit": "€", "decimals": 0}]}
QUIZ = {"title": "Repaso", "questions": [{"question": "¿Cuánto baja la factura?", "options": ["41 %", "77 %", "93 %"], "answer": 0, "why": "Lo dice el estudio."},
                                         {"question": "¿Cuándo cierran las ayudas?", "options": ["En junio", "En mayo", "En enero"], "answer": 0, "why": "Cierran en junio."},
                                         {"question": "¿Cuántas personas trabajan?", "options": ["850", "900"], "answer": 0, "why": "Son 850."}]}
CARDS = {"title": "Tarjetas", "cards": [{"front": "¿Cuántas placas?", "back": "320"}, {"front": "¿Cuánto dura la obra?", "back": "Tres semanas </script><script>alert(1)</script>"}, {"front": "¿Potencia?", "back": "555 kW"}]}
DASH = {"title": "Costes", "figures": [{"label": "Inversión", "value": 126000, "unit": "€"}, {"label": "Inventada", "value": 999, "unit": ""}], "charts": [{"title": "Gasto", "kind": "bar", "name": "Euros", "categories": ["Hoy", "Inversión"], "values": [48200, 126000]}]}


@pytest.mark.parametrize("kind,resp,cuenta,quitadas", [("calculator", CALC, {"fields": 2, "results": 1}, 0), ("quiz", QUIZ, {"questions": 2}, 1), ("flashcards", CARDS, {"cards": 2}, 1), ("dashboard", DASH, {"charts": 1}, 1)])
def test_cada_pieza_es_una_pagina_valida_y_sin_cifras_inventadas(kind, resp, cuenta, quitadas):
    p = asyncio.run(P.generate_interactive_artifact(Guion(resp).ask, kind, TEXTO, ST))
    assert page_kind.validate_html(p.html) == [] and p.counts == cuenta and p.dropped == quitadas
    assert "alert(1)</script>" not in p.html and not page_kind.script_problems(p.html)
    for mal in ("850", "555", "999"):
        assert mal not in p.html.split("id='datos'")[1].split("</script>")[0]


def test_los_valores_de_partida_que_no_salen_del_material_se_avisan():
    c = json.loads(json.dumps(CALC))
    c["inputs"][0]["value"] = 51234
    assert asyncio.run(P.generate_interactive_artifact(Guion(c).ask, "calculator", TEXTO, ST)).assumed == 1


def test_en_un_panel_con_tablas_las_cifras_las_pone_el_codigo():
    t = [{"name": "Ventas", "header": ["Mes", "Euros"], "rows": [["Enero", 10], ["Febrero", 20], ["Enero", 5]]}]
    g = Guion({"title": "V", "figures": [{"label": "Total", "table": 0, "column": "euros", "op": "sum"}], "charts": [{"title": "Por mes", "kind": "bar", "table": 0, "category": "Mes", "values": ["No está"]}]},
              {"title": "V", "figures": [{"label": "Total", "table": 0, "column": "euros", "op": "sum"}], "charts": [{"title": "Por mes", "kind": "bar", "table": 0, "category": "Mes", "values": ["Euros"]}]})
    p = asyncio.run(P.generate_interactive_artifact(g.ask, "dashboard", "", ST, tables=t))
    assert "Mes, Euros" in g.pide[1][-1]["content"] and '"values": [15, 20]' in p.html and ">35<" in p.html and page_kind.validate_html(p.html) == []


# ── bocetos ──
DIAG = {"title": "Proceso", "layout": "flujo", "groups": [], "notes": [{"id": 1, "text": "Pedido", "group": 0, "type": "inicio_fin"}, {"id": 2, "text": "¿Hay stock?", "group": 0, "type": "decision"}, {"id": 3, "text": "Enviar", "group": 0, "type": "paso"}],
        "links": [{"from": 1, "to": 2, "label": ""}, {"from": 2, "to": 3, "label": "Sí"}]}
APP = {"title": "Lista", "screens": [{"name": "Inicio", "elements": [{"type": "heading", "label": "Compra", "items": [], "goto": ""}, {"type": "input", "label": "Producto", "items": [], "goto": ""}, {"type": "button", "label": "Añadir", "items": [], "goto": "+"},
                                                                     {"type": "list", "label": "", "items": ["Pan"], "goto": ""}, {"type": "button", "label": "Ajustes", "items": [], "goto": "ajustes"}]},
                                     {"name": "Ajustes", "elements": [{"type": "checkbox", "label": "<b>Avisos</b>", "items": [], "goto": ""}]}]}


def test_si_no_se_dice_que_es_primero_se_mira_y_la_foto_va_con_la_pregunta():
    g = Guion({"kind": "diagram"}, DIAG)
    s = asyncio.run(P.sketch_to_artifact(g.ask, "Rk9UTw==", ST, blocks=3))
    assert s.kind == "diagram" and len(g.pide) == 2 and all(m[-1]["images"] == ["Rk9UTw=="] for m in g.pide) and "3 zonas" in g.pide[1][-1]["content"]


def test_una_aplicacion_dibujada_se_puede_usar():
    s = asyncio.run(P.sketch_to_artifact(Guion(APP).ask, "AA==", ST, target="app"))
    h = s.data["html"]
    assert page_kind.validate_html(h) == [] and "data-go='1'" in h and "data-add" in h and "&lt;b&gt;Avisos" in h


# ── con el almacén y por la API ──
@pytest.fixture
def almacen(tmp_path):
    return ArtifactStore(tmp_path / "a")


def _corre(almacen, art, cuerpo, **k):
    async def todo():
        return [e async for e in C.run(almacen, art, cuerpo, **k)]
    return asyncio.run(todo())


def _doc(almacen, **k):
    return almacen.create("docs", "Placas", {"title": "Placas", "lang": "es", "blocks": [{"id": "bplacas1", "type": "paragraph", "text": TEXTO}]}, **k)


def test_el_audio_se_guarda_con_el_documento_y_avisa_si_queda_viejo(almacen):
    art = _doc(almacen)
    ev = _corre(almacen, art, {"action": "audio"}, call=Guion({"title": "P", "turns": TURNOS}), voices=lambda _l: (lambda _q, _t: tono(), "say"))
    assert ev[-1]["type"] == "done" and ev[-1]["briefing"]["audio"] and ev[-1]["briefing"]["lang"] == "es" and {"voice"} <= {e.get("phase") for e in ev}
    assert C.briefing_audio(almacen, art["id"])[:4] == b"RIFF" and not C.briefing(almacen, art["id"])["stale"]
    almacen.patch(art["id"], art["revision"], [{"op": "set", "path": "/title", "value": "Otro"}])
    assert C.briefing(almacen, art["id"])["stale"]
    ev = _corre(almacen, almacen.get(art["id"]), {"action": "audio"}, call=Guion({"title": "P", "turns": TURNOS}))
    assert ev[-1]["notes"] == [{"code": "no_voice"}] and not C.briefing(almacen, art["id"])["audio"]
    C.forget_briefing(almacen, art["id"])
    assert C.briefing(almacen, art["id"]) is None


def test_una_pieza_nace_en_el_mismo_proyecto_y_no_toca_lo_abierto(almacen):
    art = _doc(almacen, project_id="prj-aaaaaaaa")
    ev = _corre(almacen, art, {"action": "interactive", "kind": "quiz"}, call=Guion(QUIZ))
    n = almacen.get(ev[-1]["artifact"]["id"])
    assert n["type"] == "page" and n["project_id"] == "prj-aaaaaaaa" and almacen.get(art["id"])["revision"] == art["revision"] and ev[-1]["notes"] == [{"code": "dropped", "n": 1}]


def test_una_hoja_da_sus_tablas_calculadas_y_sin_la_fila_del_total(almacen):
    h = almacen.create("sheet", "Ventas", {"version": 2, "active": 0, "sheets": [{"name": "V", "columns": 2, "rows": [["Mes", "Euros"], ["Enero", 10], ["Febrero", "=B2*2"], ["Total", "=SUM(B2:B3)"]]}]})
    _, tablas = C.source(almacen, h, [("extra.csv", b"Zona,Casos\nNorte,4\nSur,9\n")])
    assert tablas[0]["rows"] == [["Enero", 10], ["Febrero", 20]] and tablas[1]["header"] == ["Zona", "Casos"] and [r[1] for r in tablas[1]["rows"]] == [4, 9]


def test_sin_material_se_dice_y_no_se_llama_al_modelo(almacen):
    art = almacen.create("docs", "Vacío")
    g = Guion(QUIZ)
    assert _corre(almacen, art, {"action": "interactive", "kind": "quiz"}, call=g)[-1]["code"] == "no_text" and not g.pide
    assert _corre(almacen, art, {"action": "interactive", "kind": "calculator", "focus": "ahorro con placas"}, call=Guion(CALC))[-1]["type"] == "done"


def _boceto() -> bytes:
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (900, 500), "white")
    d = ImageDraw.Draw(im)
    for x in (60, 360, 660):
        d.rectangle([x, 180, x + 180, 300], outline="black", width=5)
    b = io.BytesIO()
    im.save(b, "JPEG")
    return b.getvalue()


@pytest.mark.parametrize("target,resp,tipo", [("diagram", DIAG, "whiteboard"), ("slide", {"title": "Placas", "subtitle": "", "points": ["Una", "Dos"], "left_title": "", "left": [], "right_title": "", "right": []}, "slides"),
                                              ("slide", {"title": "A favor y en contra", "subtitle": "", "points": [], "left_title": "Sí", "left": ["Una"], "right_title": "No", "right": ["Dos"]}, "slides"), ("app", APP, "page")])
def test_un_boceto_acaba_en_su_entorno(almacen, target, resp, tipo):
    art = _doc(almacen)
    ev = _corre(almacen, art, {"action": "sketch", "target": target}, see=Guion(resp), image=_boceto())
    assert ev[-1]["type"] == "done", ev[-1]
    n = almacen.get(ev[-1]["artifact"]["id"])
    assert n["type"] == tipo
    if tipo == "whiteboard":
        assert len(n["content"]["nodes"]) == 3 and len(n["content"]["edges"]) == 2


def test_una_foto_rota_o_un_modelo_caido_son_un_aviso(almacen):
    art = _doc(almacen)
    assert _corre(almacen, art, {"action": "sketch"}, see=Guion(DIAG), image=b"nada")[-1]["type"] == "error"

    async def cae(*_a):
        raise ConnectionError("motor parado")
    assert _corre(almacen, art, {"action": "audio"}, call=cae)[-1]["code"] == "model"


def test_por_la_api(entorno, monkeypatch):  # noqa: F811
    m, abrir = entorno
    m.plan = lambda _c: {"content": json.dumps(QUIZ)}
    monkeypatch.setattr(duo, "system_voices", lambda _l: [])
    with abrir() as c:
        a = c.post("/api/art", json={"type": "docs", "title": "Placas", "content": {"title": "Placas", "lang": "es", "blocks": [{"id": "bplacas1", "type": "paragraph", "text": TEXTO}]}}).json()
        u = f"/api/studio/{a['id']}"
        assert c.get(u + "/panel").json() == {"voices": "", "vision": "", "briefing": None}
        r = c.post(u + "/panel", json={"action": "interactive", "kind": "quiz"})
        fin = json.loads(r.text.strip().split("data: ")[-1])
        assert fin["type"] == "done" and c.get(f"/api/art/{fin['artifact']['id']}").json()["type"] == "page"
        assert c.post(u + "/panel", json={"action": "nada"}).status_code == 400
        assert c.post(u + "/panel", json={"action": "audio", "incognito": True}).status_code == 403
        assert c.post(u + "/panel", json={"action": "sketch", "image": base64.b64encode(_boceto()).decode()}).json()["detail"] == "no_vision"
        assert c.get(u + "/briefing/audio").status_code == 400 and c.get(u + "/briefing").json() == {"briefing": None}
        assert c.delete(u + "/briefing").json() == {"removed": True}
