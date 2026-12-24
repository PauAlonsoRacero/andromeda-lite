"""P23 (Router v2), P24 (banco), P25 (rutas por configuración), P34 (señales y recetas) y P35 (feedback e intención)."""
import asyncio
import json

import pytest

from app.core.linear_orchestrator import LEVELS, _complexity_score, _score_to_level, decide_power
from app.core.routing import cascade, difficulty, feedback, policy, recipes, route, signals
from app.core.routing.features import extract
from app.core.routing.requirements import eligible

# 40 prompts (20 es, 20 en) con nivel esperado para la regresión de v2
REGRESION = [("hola", "low"), ("gracias", "low"), ("traduce 'perro' al inglés", "low"), ("¿capital de Francia?", "low"),
             ("buenos días", "low"), ("define efímero", "low"), ("escribe un correo para pedir vacaciones", "mid"),
             ("explica qué es la fotosíntesis", "mid"), ("redacta una invitación de cumpleaños", "mid"),
             ("compara Python y JavaScript", "mid"), ("explica qué es la inflación", "mid"), ("resume Don Quijote", "mid"),
             ("refactoriza esta función: def f(x): return x", "high"), ("depura este traceback de Python", "high"),
             ("diseña un esquema de base de datos con su código SQL", "high"), ("escribe tests unitarios en python", "high"),
             ("optimiza esta consulta SQL con índices", "high"), ("implementa una cola de prioridad en python", "high"),
             ("piensa a fondo: plan de migración de un monolito", "high"), ("diseña e implementa un compilador con tests", "high"),
             ("hi", "low"), ("thanks", "low"), ("translate 'dog' to Spanish", "low"), ("capital of Japan?", "low"),
             ("good morning", "low"), ("define ephemeral", "low"), ("write an email asking for time off", "mid"),
             ("explain photosynthesis", "mid"), ("draft a birthday invitation", "mid"), ("compare Python and JavaScript", "mid"),
             ("explain inflation", "mid"), ("summarize Hamlet", "mid"), ("refactor this function: def f(x): return x", "high"),
             ("debug this Python traceback", "high"), ("design a database schema with SQL code", "high"),
             ("write python unit tests", "high"), ("optimize this SQL query with indexes", "high"),
             ("implement a priority queue in python", "high"), ("think hard: monolith migration plan", "high"),
             ("design and implement a compiler with tests", "high")]


def test_regresion_40_prompts_v2_no_baja_de_nivel_suficiente():
    cfg = {**policy.DEFAULTS, "v2": True}
    malos = []
    for p, esperado in REGRESION:
        lvl = route(p, cfg=cfg)[0].level
        if LEVELS.index(lvl) < LEVELS.index(esperado) - 1 or (esperado == "low" and lvl in ("high", "ultra")):
            malos.append((p, esperado, lvl))
    assert len(REGRESION) == 40 and len(malos) <= 4, malos


def test_v1_identico_por_defecto_snapshot():
    for p, _ in REGRESION:
        d = decide_power(p)
        assert d.level == _score_to_level(_complexity_score(p)) and d.score == round(_complexity_score(p), 2)


def test_requisitos_duros_desconocido_no_cumple():
    f = extract("¿qué hay en la foto?", images=1)
    caps = {"m-low": {"vision": None}, "m-high": {"vision": True}}
    ok, motivos = eligible({"low": "m-low", "high": "m-high"}, f, lambda m: caps[m])
    assert ok == {"high": "m-high"} and motivos


def test_router_respeta_requisitos_y_razon_por_etapas():
    caps = {"a": {"vision": False}, "b": {"vision": True}}
    dec, f, trazas = route("describe la imagen", model_by_level={"low": "a", "ultra": "b"}, caps=lambda m: caps[m], images=1,
                           cfg={**policy.DEFAULTS, "v2": True})
    assert dec.level == "ultra" and "requisitos" in dec.reason and "dificultad" in dec.reason


def test_penalizacion_por_cambio_mantiene_el_cargado_si_basta():
    dec, _, _ = route("hola", model_by_level={"low": "a", "high": "b"}, loaded_model="b", cfg={**policy.DEFAULTS, "v2": True})
    assert dec.level == "high" and "ya cargado" in dec.reason


def test_cascada_sube_como_maximo_uno():
    assert cascade.next_level("low") == "mid" and cascade.next_level("ultra") is None
    assert cascade.verify("json", '{"a": 1}')[0] and not cascade.verify("json", "{a:")[0]
    assert not cascade.verify("python", "```python\ndef f(:\n```")[0]
    assert not cascade.verify("citations", "ver [3]", sources=["a"])[0]


def test_dificultad_usa_vecinos_y_degrada_a_lexico():
    s, why = difficulty.score("hola qué tal")
    assert 0 <= s <= 1 and "léxico" in why
    assert difficulty.knn("zzzz qqqq")[0] is None


# ── P25 ───────────────────────────────────────────────────────────────────────────────────────────
def test_rutas_validas_invalidas_y_preferencias():
    cfg = {**policy.DEFAULTS, "routes": [
        {"name": "traducir", "match": ["traduce", "translate"], "prefer": {"max_level": "low"}},
        {"name": "rota", "match": ["x"], "prefer": {"level": "enorme"}},
        {"name": "codigo", "when": {"code": True}, "prefer": {"min_level": "high"}}]}
    ok, avisos = policy.valid_routes(cfg)
    assert [r["name"] for r in ok] == ["traducir", "codigo"] and any("enorme" in a for a in avisos)
    assert route("traduce este texto largo y complejo sobre física cuántica, por qué y cómo", cfg={**cfg, "v2": True})[0].level == "low"
    assert route("def f(x): return x  # mejóralo", cfg={**cfg, "v2": True})[0].level in ("high", "ultra")


def test_api_explain():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.routes import routing
    app = FastAPI()
    app.include_router(routing.router)
    with TestClient(app) as c:
        d = c.get("/api/routing/explain", params={"q": "piensa a fondo sobre esto"}).json()
    assert d["level"] in LEVELS and "signals" in d and d["recipe"]["name"] == "deep"


# ── P34 ───────────────────────────────────────────────────────────────────────────────────────────
def test_senales_en_paralelo_con_tope_de_tiempo():
    async def lenta(req, st):
        await asyncio.sleep(1)
        return signals.Signal("lenta", 1)
    sig = asyncio.run(signals.evaluate({"prompt": "hola"}, signals=(*signals.DEFAULT, lenta)))
    assert "complexity" in sig and "lenta" not in sig


def test_recetas_and_or_not_y_pii_fuerza_local():
    sig = asyncio.run(signals.evaluate({"prompt": "mi DNI es 12345678Z y mi IBAN ES9121000418450200051332"}))
    recs, avisos = recipes.load()
    assert avisos == []
    assert recipes.pick(sig, recs)["name"] == "private" and sig["risk"].value["pii"] > 0.5
    assert recipes.cond({"all": [{"signal": "modality", "eq": "text"}, {"not": {"signal": "risk.injection", "truthy": True}}]}, sig)
    assert recipes.validate({"name": "x", "when": {}, "do": {"cascade": {"max_up": 2}}})


def test_modelos_virtuales():
    v = recipes.virtual_models()
    assert v["andromeda/private"] == "private" and v["andromeda/fast"] == "fast"


# ── P35 ───────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("texto,clave,valor", [
    ("piensa a fondo", "min_level", "high"), ("think hard about it", "min_level", "high"), ("réfléchis bien", "min_level", "high"),
    ("denk gründlich nach", "min_level", "high"), ("请仔细想", "min_level", "high"), ("rápido, por favor", "max_level", "mid"),
    ("answer briefly", "max_level", "mid"), ("hazlo en privado", "force_local", True), ("offline please", "force_local", True)])
def test_parser_de_intencion_multilingue(texto, clave, valor):
    assert signals.parse_intent(texto).get(clave) == valor


def test_feedback_sin_texto_y_nada_en_incognito(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    assert feedback.record(request_id="r", prompt="SECRETO", level="mid", score=0.3, features={}, incognito=True) is None
    feedback.record(request_id="r", prompt="SECRETO", level="mid", score=0.3, features={"tokens": 5, "prompt": "SECRETO"})
    texto = (tmp_path / "router_feedback.jsonl").read_text(encoding="utf-8")
    assert "SECRETO" not in texto and feedback.clear() == 1 and feedback.events() == []


def test_tune_mejora_y_no_se_aplica(tmp_path):
    evs = [{"score": s / 100, "level": "mid", "override": ("low" if s < 40 else "high"), "thumbs": None, "retry": False}
           for s in range(0, 100, 1)] * 2
    out = tmp_path / "routing.generated.yaml"
    res = feedback.tune({"mid": 0.22, "high": 0.50, "ultra": 0.66}, out, evs)
    assert res["ok"] and res["acierto_despues"] > res["acierto_antes"] and res["aplicado"] is False
    assert "NO se aplica sola" in out.read_text(encoding="utf-8")
    assert feedback.tune({"mid": 0.2, "high": 0.5, "ultra": 0.7}, None, evs[:10])["ok"] is False


# ── P24 ───────────────────────────────────────────────────────────────────────────────────────────
def test_banco_del_router():
    from eval import routing_eval as re_
    casos = re_.load()
    textos = [c for c in casos if c["tipo"] == "texto"]
    assert len(textos) >= 200 and sum(c["tipo"] == "imagen" for c in casos) >= 20
    assert abs(sum(c["idioma"] == "es" for c in casos) - sum(c["idioma"] == "en" for c in casos)) <= 4
    _, res = re_.run(casos)
    assert res["siempre-ultra"]["APGR"] == 1.0 and res["siempre-low"]["APGR"] == 0.0
    assert res["v2"]["calidad_%"] >= res["v1"]["calidad_%"] - 2
    assert json.dumps(res)
