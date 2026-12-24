"""Las suites de evaluación del enrutado de capacidades (eval/andromeda_suites/capacidades.py, eval/capacidades_eval.py).
Aquí NO se mide el enrutador: se comprueba que la HERRAMIENTA DE MEDIDA es fiable (banco íntegro, determinista, puerta, A/B bien formado)."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest

from app.agent.loop import ModelReply
from eval import capacidades_eval as CE
from eval.andromeda_suites import capacidades as C
from eval.std import registry as R
from eval.std.runners import Ctx

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def ruta():
    return asyncio.run(C.medir_ruta(None, log=lambda s: None))


def test_banco_integro():
    b = C.banco()
    casos = b["casos"]
    ids = [c["id"] for c in casos]
    assert len(ids) == len(set(ids)) and len(casos) >= 120
    skills = {p.name for p in (ROOT / "config" / "skills").rglob("*") if p.is_dir()} | {p.parent.name for p in (ROOT / "config" / "skills").rglob("SKILL.md")}
    for c in casos:
        assert c["partition"] in ("test", "calibration") and c["query"].strip() and c["variante"]
        if c["expected"]:
            assert c["expected"].startswith("skill:") and c["expected"][6:] in skills, c["id"]
    # los grupos no se reparten entre partición de calibración y de test (sin fuga)
    por_grupo: dict[str, set] = {}
    for c in casos:
        por_grupo.setdefault(c["group"], set()).add(c["partition"])
    assert all(len(v) == 1 for v in por_grupo.values())
    assert sum(1 for c in casos if c["partition"] == "test") >= 70 and sum(1 for c in casos if c["partition"] == "calibration") >= 25
    assert sum(1 for c in casos if not c["expected"]) >= 15 and {"formal", "coloquial", "sin_tildes", "ingles", "negativo", "ambigua"} <= {c["variante"] for c in casos}
    assert b["huella"] == C._huella(b), "el banco cambió: sube `version` y regenera `huella` (y el suelo con --guardar-suelo)"


def test_suites_registradas_y_en_el_plan_de_evaluar():
    R.cargar_todo()
    assert {"capacidades_ruta", "capacidades_agente"} <= set(R.REGISTRO)
    from eval import evaluar
    assert {"capacidades_ruta", "capacidades_agente"} <= set(evaluar.ANDROMEDA_IDS)
    assert {e["id"] for e in R.plan("rapido")} >= {"capacidades_ruta", "capacidades_agente"}


def test_ruta_es_determinista_y_distingue_registros(ruta):
    assert ruta["determinista_bm25"] is True
    b = ruta["configuraciones"]["bm25"]
    assert b["produccion"]["test"]["n"] == b["todas"]["test"]["n"] >= 70
    # en «todas» las skills pendientes de gate SÍ se pueden elegir; en «produccion» nunca se elige una pendiente
    pendientes = {"pipeline-ci", "tdd-rojo-verde", "mensaje-de-commit", "notas-de-version"}
    assert not any((f["elegida"] or "")[6:] in pendientes for f in b["produccion"]["filas"])
    assert any((f["elegida"] or "")[6:] in pendientes for f in b["todas"]["filas"])


def test_ruta_sin_embeddings_avisa_y_solo_mide_bm25(ruta):
    assert list(ruta["configuraciones"]) == ["bm25"] and ruta["mejor"] == "bm25"
    assert any("BM25" in a for a in ruta["avisos"])


def test_puerta_pasa_con_el_suelo_y_falla_si_empeora(ruta, tmp_path, monkeypatch):
    monkeypatch.setattr(CE, "SUELO", tmp_path / "suelo.json")
    assert "no hay suelo" in CE.puerta(ruta)[0]
    CE.guardar_suelo(ruta)
    assert CE.puerta(ruta) == []
    peor = json.loads(json.dumps(ruta))
    peor["configuraciones"]["bm25"]["produccion"]["test"]["top1"]["puntuacion"] -= 0.10
    assert any("top1" in f for f in CE.puerta(peor))
    otro = json.loads(json.dumps(ruta))
    otro["banco"]["huella"] = "otra"
    assert "banco cambió" in CE.puerta(otro)[0]


def test_comparar_y_markdown(ruta):
    previo = json.loads(json.dumps(ruta))
    previo["configuraciones"]["bm25"]["produccion"]["test"]["top1"]["puntuacion"] -= 0.05
    d = CE.comparar(ruta, previo)
    assert any("bm25/produccion" in x and "top-1" in x for x in d)
    previo["banco"]["huella"] = "x"
    assert "NO son comparables" in CE.comparar(ruta, previo)[0]
    m = CE.md(ruta, d)
    assert "| bm25 | produccion |" in m and "## Fallos" in m


def _chat_falso(decir_use_skill: bool):
    async def chat(msgs, opts):
        h = re.search(r"use_skill\(([^)]+)\)", msgs[0]["content"])
        return ModelReply("", [{"name": "use_skill", "arguments": {"name": h.group(1)}}]) if (h and decir_use_skill) else ModelReply("respuesta directa")
    return chat


def test_agente_ab_bien_formado_y_el_enrutador_se_nota_con_un_modelo_que_obedece():
    R.cargar_todo()
    ctx = Ctx(modelo="falso", chat=_chat_falso(True), n=16, opciones={"ollama_url": None})
    r = asyncio.run(C.run_agente(R.REGISTRO["capacidades_agente"], ctx))
    assert r["estado"] == "ok" and r["n_items"] == 16
    s = r["submetricas"]
    assert s["con_enrutador"]["puntuacion"] >= s["sin_enrutador"]["puntuacion"]
    assert s["parejas_discordantes"]["mejora_con_enrutador"] >= s["parejas_discordantes"]["empeora_con_enrutador"]
    assert s["embebedor"] == "bm25" and {f["id"] for f in r["items"]}
    # dos llamadas al modelo por caso (con y sin enrutador)


def test_agente_modelo_que_nunca_llama_herramientas_puntua_igual_en_los_dos_brazos():
    R.cargar_todo()
    ctx = Ctx(modelo="mudo", chat=_chat_falso(False), n=16, opciones={"ollama_url": None})
    r = asyncio.run(C.run_agente(R.REGISTRO["capacidades_agente"], ctx))
    s = r["submetricas"]
    # sin tool-calling el brazo SIN enrutador nunca carga nada: acierta solo las peticiones sin skill
    assert s["carga_correcta_sin"]["aciertos"] == 0 and s["carga_espuria_sin"]["aciertos"] == 0
    # el enrutador solo puede cargar inyectando (entrega auto): ayuda (parejas a favor) y su coste son las inyecciones equivocadas
    assert s["parejas_discordantes"]["mejora_con_enrutador"] >= s["parejas_discordantes"]["empeora_con_enrutador"]


def test_ruta_como_suite_usa_cache_y_es_independiente_del_modelo():
    R.cargar_todo()
    C._CACHE_RUTA.clear()
    ctx = Ctx(modelo="a", chat=_chat_falso(False), opciones={"ollama_url": None})
    r1 = asyncio.run(C.run_ruta(R.REGISTRO["capacidades_ruta"], ctx))
    r2 = asyncio.run(C.run_ruta(R.REGISTRO["capacidades_ruta"], Ctx(modelo="b", chat=_chat_falso(False), opciones={"ollama_url": None})))
    assert r1["puntuacion"] == r2["puntuacion"] and r2["submetricas"]["reutilizada_en_esta_ejecucion"] is True
    assert r1["submetricas"]["independiente_del_modelo"] and r1["submetricas"]["tabla"]


# ── calibración de umbrales por embedder ───────────────────────────────────────────────────────────────────────────────
def _fila(i, esperada, elegida, conf, part="calibration", riesgo="medium", outcome="ROUTE"):
    return {"id": str(i), "esperada": esperada, "elegida": elegida, "confianza": conf, "particion": part, "riesgo": riesgo,
            "outcome": outcome, "ok": elegida == esperada}


def test_calibrar_umbrales_separa_aciertos_de_ruidos():
    from eval.andromeda_suites import capacidades as C
    filas = [_fila(i, "skill:a", "skill:a", 0.8) for i in range(10)] + [_fila(100 + i, None, "skill:b", 0.35) for i in range(10)]
    r = C.calibrar_umbrales(filas)
    assert 0.35 < r["base"] <= 0.8                           # corta el ruido (0.35) sin perder los aciertos (0.8)
    assert r["ok_calibracion"] == 1.0 and r["equivocada_calibracion"] == 0.0
    assert r["umbrales"]["low"] < r["umbrales"]["medium"] < r["umbrales"]["high"] <= r["umbrales"]["destructive"]


def test_calibrar_ignora_la_particion_test():
    from eval.andromeda_suites import capacidades as C
    solo_test = [_fila(i, "skill:a", "skill:a", 0.8, part="test") for i in range(5)]
    assert C.calibrar_umbrales(solo_test)["n"] == 0


def test_hub_umbrales_por_embedder(tmp_path):
    import json
    from app.capabilities import agent_hook as ah
    from app.capabilities.decision import RISK_THRESHOLDS
    h = ah.CapabilityHub(tmp_path)
    assert h.thresholds("ollama|m|d1|8") == RISK_THRESHOLDS
    h.dir.mkdir(parents=True, exist_ok=True)
    (h.dir / "thresholds.json").write_text(json.dumps({"by_embedder": {"ollama|m|d1|8|x": {"low": 0.61, "medium": 0.71}}}), encoding="utf-8")
    assert h.thresholds("ollama|m|d1|8|x")["medium"] == 0.71
    assert h.thresholds("ollama|m|d2|8|x")["medium"] == 0.71        # mismo modelo con otro digest: sirve de punto de partida
    assert h.thresholds("ollama|otro|d|8|x")["medium"] == RISK_THRESHOLDS["medium"]
    assert h.thresholds(None)["medium"] == RISK_THRESHOLDS["medium"]    # BM25 no usa lo calibrado para embeddings


def test_decision_expone_confianza(tmp_path):
    import asyncio
    from eval.andromeda_suites import capacidades as C
    reg = C._registro_skills()
    caps = C._caps(reg, todas=True)
    filas, _ = asyncio.run(C._medir(C.banco()["casos"][:6], caps, None, todas=True, umbrales=C.PERMISIVOS))
    assert all("confianza" in f and "riesgo" in f for f in filas)
    assert any(f["confianza"] > 0 for f in filas)


def test_medir_ruta_calibrar_con_embedder_determinista(monkeypatch):
    """Humo extremo a extremo de --calibrar sin Ollama: un embedder hasheado hace de modelo de embeddings."""
    import asyncio
    from app.capabilities.embedder import HashEmbedder
    from eval.andromeda_suites import capacidades as C

    async def falso(base, filtro=None):
        return [{"nombre": "hash", "emb": HashEmbedder(128), "digest": "d", "dim": 128}], []
    monkeypatch.setattr(C, "embebedores", falso)
    res = asyncio.run(C.medir_ruta("http://x", calibrar=True, log=lambda *_: None))
    assert {"bm25", "hash", "hash+cal"} <= set(res["configuraciones"])
    cal = res["configuraciones"]["hash+cal"]
    assert cal["clave_embedder"] == "hash-v1|128" and cal["umbrales"]["low"] <= cal["umbrales"]["medium"]
    assert cal["calibracion_info"]["n"] > 0
    from eval import capacidades_eval as E
    assert E.umbrales_json(res)["by_embedder"]["hash-v1|128"] == cal["umbrales"]
    assert "Umbrales calibrados" in E.md(res, [])


def test_agente_ab_tiene_tercer_brazo_calibrado_con_embedder(monkeypatch):
    from app.capabilities.embedder import HashEmbedder

    async def falso(base, filtro=None):
        return [{"nombre": "hash", "emb": HashEmbedder(128), "digest": "d", "dim": 128}], []
    monkeypatch.setattr(C, "embebedores", falso)
    R.cargar_todo()
    r = asyncio.run(C.run_agente(R.REGISTRO["capacidades_agente"], Ctx(modelo="falso", chat=_chat_falso(True), n=12, opciones={"ollama_url": "http://x"})))
    s = r["submetricas"]
    assert s["embebedor"] == "hash" and "con_enrutador_calibrado" in s and s["umbrales_calibrados"]["low"] <= s["umbrales_calibrados"]["medium"]
    assert {"mejora", "empeora"} <= set(s["parejas_discordantes_cal"])
