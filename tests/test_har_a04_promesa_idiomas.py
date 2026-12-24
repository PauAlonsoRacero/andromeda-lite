"""HAR-A04: «promete y no hace» por idioma (es, en, ca, fr, de, zh) + criterio estructural (plan con pasos sin hacer)."""
import json
from pathlib import Path

from app.agent import promesa
from app.agent.loop import AgentLoop, ModelReply, promete_sin_hacer
from app.agent.plan import PlanStore
from _har_a_comun import ToolContext, default_registry, guion, run, ws  # noqa: F401

RAIZ = Path(__file__).resolve().parents[1]


def test_todos_los_idiomas_de_la_interfaz_tienen_patrones():
    assert set(promesa.PATRONES) == {"es", "en", "ca", "fr", "de", "zh"}


def test_metricas_guardadas_coinciden_con_el_corpus():
    corpus = json.loads((RAIZ / "tests/fixtures/har_a04_promesas.json").read_text(encoding="utf-8"))
    guardadas = json.loads((RAIZ / "tests/manifests/har_a04_metricas.json").read_text(encoding="utf-8"))["por_idioma"]
    assert promesa.metricas(corpus) == guardadas
    assert {c["lang"] for c in corpus} == set(promesa.PATRONES)
    for lang, m in guardadas.items():
        assert m["tp"] + m["fn"] >= 3 and m["fp"] + m["tn"] >= 3, lang      # positivos y negativos en cada idioma
        assert m["precision"] >= 0.75 and m["recall"] >= 0.75, (lang, m)


def test_compatibilidad_con_la_funcion_de_siempre():
    assert promete_sin_hacer("Estoy reescribiendo el HTML, te notificaré.")
    assert promete_sin_hacer("Je vais créer le fichier maintenant.")
    assert not promete_sin_hacer("He creado index.html.")


def test_plan_pendiente():
    assert promesa.plan_pendiente([{"text": "a", "status": "done"}, {"text": "b", "status": "pending"},
                                   {"text": "c", "status": "in_progress"}, {"text": "d", "status": "skipped"}]) == ["b", "c"]
    assert promesa.plan_pendiente(None) == []


def test_final_con_plan_pendiente_devuelve_el_turno_una_vez(ws, tmp_path):  # noqa: F811  (fixture importada de _har_a_comun)
    store = PlanStore(tmp_path / "plans")
    store.set("c1", [{"text": "Crear index.html", "status": "done"}, {"text": "Añadir estilos", "status": "pending"}])
    chat = guion(ModelReply(content="Listo, he terminado."), ModelReply(content="Sigue faltando, no puedo."))
    loop = AgentLoop(default_registry(), chat, ToolContext(ws), max_rounds=6, plan_store=store, conv_id="c1")
    r = run(loop)
    assert r.text == "Sigue faltando, no puedo."                       # solo un aviso: no mantiene vivo el turno
    ultimo = chat.vistos[1][0]
    assert any("Añadir estilos" in str(m.get("content")) and m.get("role") == "user" for m in ultimo)


def test_sin_plan_no_hay_aviso_estructural(ws):  # noqa: F811  (fixture importada de _har_a_comun)
    chat = guion(ModelReply(content="He creado el archivo."))
    r = run(AgentLoop(default_registry(), chat, ToolContext(ws), max_rounds=6))
    assert r.text == "He creado el archivo." and len(chat.vistos) == 1
