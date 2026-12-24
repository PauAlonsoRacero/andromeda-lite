"""Maestro de routing r2 — AND-309, 310, 311, 319, 322, 323, 324, 326, 327, 329 (sin red ni modelos reales)."""
import random

from app.capabilities import filters
from app.capabilities.embedder import HashEmbedder
from app.capabilities.exemplars import ExemplarIndex, LearningLoop, blind_verdict, decide_signals, run_ablation
from app.capabilities.lifecycle import (CapabilityFeedback, ChainStats, Enforcer, McpGateway, McpTool, PairVerifier, enforcement_level,
                                        expand_with_producers, inherit_route, should_retire, suggest_uninstalled)
from app.capabilities.registry import Capability, CapabilityRegistry

E = HashEmbedder(128)


def _idx(**kw):
    ix = ExemplarIndex(E.key, **kw)
    for t, lv in [("hola qué tal", "low"), ("buenos días", "low"), ("demuestra este teorema de álgebra lineal", "ultra"),
                  ("refactoriza este módulo de python con tests", "high")]:
        ix.add(E.embed_query(t), lv, source="seed", seed=True)
    return ix


# ── AND-309 ────────────────────────────────────────────────────────────────
def test_vecino_mas_cercano_acierta_y_margen_bajo_sube_nunca_baja(tmp_path):
    ix = _idx(path=tmp_path / "ex.json")
    lvl, why = ix.decide(E.embed_query("demuestra el teorema de álgebra lineal"), "mid")
    assert lvl == "ultra"
    lvl2, _ = ix.decide(E.embed_query("hola qué tal"), "high")
    assert lvl2 == "high"                                                   # no baja por incertidumbre ni por vecinos
    ambiguo = ExemplarIndex(E.key, min_margin=0.99)
    ambiguo.add(E.embed_query("x"), "low", source="seed", seed=True); ambiguo.add(E.embed_query("x y"), "mid", source="seed", seed=True)
    assert ambiguo.decide(E.embed_query("x z"), "mid")[0] == "high"           # margen bajo → sube
    assert ExemplarIndex(E.key, tmp_path / "ex.json").items and not ExemplarIndex("otro|1", tmp_path / "ex.json").items   # otro embebedor invalida


# ── AND-310 ────────────────────────────────────────────────────────────────
def test_escritura_protegida_y_veredictos():
    ix = _idx()
    v = E.embed_query("resume este texto largo sobre economía")
    assert ix.add(v, "low", source="judge")[0]
    assert ix.add(v, "low", source="judge") == (False, "casi duplicado")
    ix.eval_hashes.add("h-eval")
    assert ix.add(E.embed_query("pregunta de evaluación única"), "mid", source="judge", text_hash="h-eval") == (False, "pertenece al conjunto de evaluación")
    assert ix.revise(0, "high") == (False, "ejemplar inicial inmutable")
    n = len(ix.items) - 1
    assert ix.revise(n, "mid")[0] is False and ix.revise(n, "mid")[0] is True       # histéresis
    assert ix.remove(0) is False and ix.remove(n) is True
    assert blind_verdict("a", "b", lambda x, y: "???", random.Random(1)) == (None, "veredicto dudoso")
    assert blind_verdict("a", "b", lambda x, y: "EMPATE")[0] == "cheap"
    assert blind_verdict("mal", "bien", lambda x, y: "A", verifiable=lambda r: r == "bien")[0] == "strong"      # manda la comprobación
    loop = LearningLoop(ix, budget_runs=1)
    assert loop.learn(E.embed_query("otra pregunta nueva distinta"), "h1", "low", "high", None) == (False, "veredicto dudoso: no escribe")
    assert loop.should_probe(0.0) is False                                  # tope de presupuesto agotado


# ── AND-311 ────────────────────────────────────────────────────────────────
def test_ablacion_adopta_solo_con_intervalos_separados():
    casos = list(range(100))
    rep = run_ablation(casos, {"rules": lambda c: (c < 70, 10.0), "rules+knn": lambda c: (c < 95, 10.0), "rules+cx": lambda c: (c < 72, 10.0)})
    ad = decide_signals(rep)
    assert ad["rules+knn"] is True and ad["rules+cx"] is False


# ── AND-319 ────────────────────────────────────────────────────────────────
def test_productores_y_cadenas():
    r = CapabilityRegistry()
    r.upsert(Capability("t:buscar", "mcp_tool", "buscarPedidosPorCorreo", desc_en="find orders", produces=["id_pedido"]))
    r.upsert(Capability("t:reembolsar", "mcp_tool", "reembolsar", desc_en="refund", consumes=["id_pedido"]))
    orden, sin = expand_with_producers("t:reembolsar", r)
    assert orden == ["t:buscar", "t:reembolsar"] and sin == []
    assert expand_with_producers("t:reembolsar", r, have={"id_pedido"})[0] == ["t:reembolsar"]
    assert expand_with_producers("t:reembolsar", r, max_tokens=1)[1] == ["id_pedido"]
    cs = ChainStats()
    for _ in range(3):
        cs.observe("planificar", "probar")
    assert cs.suggest_next("planificar") == ["probar"] and cs.suggest_next("probar") == []
    assert inherit_route({"outcome": "ROUTE", "capability_id": "x", "request_id": "r"})["parent_route"]["capability_id"] == "x" and inherit_route(None) == {}


# ── AND-322 ────────────────────────────────────────────────────────────────
def test_niveles_de_imposicion():
    duro = Capability("a", "skill", "migrar-bd", risk="destructive")
    blando = Capability("b", "skill", "estilo", risk="low")
    en = Enforcer()
    assert enforcement_level(duro) == "hard" and enforcement_level(blando) == "soft"
    assert enforcement_level(blando, project_gate=True) == "hard"
    assert en.check_write(duro, loaded=False, level="hard")[0] == "block"
    assert en.check_write(duro, loaded=True, level="hard")[0] == "allow"
    assert en.check_write(blando, loaded=False, level="soft")[0] == "advise" and en.check_write(blando, loaded=False, level="soft")[0] == "allow"
    assert en.check_write(duro, loaded=False, level="hard", escape=True)[0] == "allow" and en.log == [("escape", "a")]


# ── AND-323 ────────────────────────────────────────────────────────────────
def test_retroalimentacion():
    fb = CapabilityFeedback()
    assert fb.score("nueva", 0.5) == 0.5                                    # sin evidencia: solo similitud
    for _ in range(3):
        fb.record("rota", "harmful", vec=E.embed_query("x"))
    assert fb.state("rota") == "archived" and fb.score("rota", 0.9) == 0.0
    for v in ["harmful", "harmful", "useful", "harmful"]:
        fb.record("dudosa", v)
    assert fb.state("dudosa") == "suspicious"
    for _ in range(5):
        fb.record("dudosa", "useful")
    assert fb.state("dudosa") == "active"                                   # se restaura sola
    fb.record("buena", "useful", vec=E.embed_query("resume el informe")); fb.record("buena", "harmful", vec=E.embed_query("borra todo"))
    assert fb.score("buena", 0.5, E.embed_query("borra todo")) < fb.score("buena", 0.5, E.embed_query("resume el informe"))
    fb.relabel("buena", 1, "useful")
    assert fb.recs["buena"].verdicts == ["useful", "useful"]


# ── AND-324 ────────────────────────────────────────────────────────────────
def test_retirada_por_modelo():
    assert should_retire(0.9, 0.8, 0.4)[0] is True
    assert should_retire(0.9, 0.0, 0.0)[0] is False and should_retire(0.9, 0.0, 0.0)[1]["never_worked"]
    assert should_retire(0.3, 0.8, 0.4)[0] is False


# ── AND-326 ────────────────────────────────────────────────────────────────
def test_descubrimiento_solo_sugiere():
    ext = [Capability("e:pdf", "skill", "pdf-forms", desc_en="fill pdf forms", desc_es="rellenar formularios pdf", origin="repo-a"),
           Capability("e:peligro", "skill", "pdf-rm", desc_es="rellenar formularios pdf", risk="high"),
           Capability("e:sucia", "skill", "pdf-x", desc_es="rellenar formularios pdf", scan_findings=1)]
    seen: set = set()
    s = suggest_uninstalled("rellenar formularios pdf", 0.0, ext, seen)
    assert len(s) == 1 and "andromeda skills install repo-a/pdf-forms" in s[0]
    assert suggest_uninstalled("rellenar formularios pdf", 0.0, ext, seen) == []             # no repite
    assert suggest_uninstalled("rellenar formularios pdf", 0.9, ext, set()) == []            # una instalada encaja


# ── AND-327 ────────────────────────────────────────────────────────────────
def test_pasarela_mcp_tres_meta_herramientas():
    tools = [McpTool(f"s__t{i}", "s", f"t{i}", f"herramienta numero {i} para listar archivos", {"required": ["ruta"]}) for i in range(100)]
    gw = McpGateway(tools, filters.FilterPolicy(blocked_ids={"s__t5"}), lambda t, a: f"ok {t.name} <script>", sanitize=lambda s: s.replace("<script>", ""))
    assert len(gw.definitions()) == 3 and gw.buscar("herramienta numero 5 listar")
    assert all(h["id"] != "s__t5" for h in gw.buscar("herramienta numero 5 listar"))
    assert "error" in gw.llamar("s__t5", {"ruta": "x"}) and "esquema" in gw.llamar("s__t1", {"ruta": "x"})["error"]
    assert gw.esquema("s__t5")["error"] and gw.esquema("s__t1")["schema"]
    assert "faltan" in gw.llamar("s__t1", {})["error"] and gw.llamar("s__t1", {"ruta": "x"}) == {"result": "ok t1 "}


# ── AND-329 ────────────────────────────────────────────────────────────────
def test_verificador_par():
    cap = Capability("c", "skill", "borrar", desc_es="borra carpetas", risk="destructive", effects=True)
    v = PairVerifier(lambda q, ficha: {"ok": 0.95, "mismatch": 0.03, "missing_input": 0.02} if "borra" in q else {"ok": 0.2, "mismatch": 0.7, "missing_input": 0.1})
    assert v("borra la carpeta x", cap)[0] == "ok" and v("hazme un café", cap)[0] == "mismatch"
    dudoso = PairVerifier(lambda q, f: {"ok": 0.8, "mismatch": 0.1, "missing_input": 0.1})
    assert dudoso("x", cap)[0] == "mismatch"                                # ok pero bajo el umbral destructivo (0.9)
    th = dudoso.calibrate([("q", cap, False)] * 5 + [("q", cap, True)] * 5)
    assert th["destructive"] >= 0.9


def test_servicio_y_suelo_de_riesgo_en_router_v2(monkeypatch):
    from app.capabilities import service
    from app.core.routing import router_v2
    class Sk:
        id, name, description, triggers, body, plugin = "resumir", "resumir", "Resume documentos largos", "resume, resumen", "cuerpo", ""
    reg, st = service.rebuild_registry(skills=[Sk()], mcp_tools=[("fs", "borrar", "Borra una carpeta", {"risk": "destructive"})])
    assert st["skill"]["added"] == 1 and st["mcp_tool"]["added"] == 1
    assert service.rebuild_registry(reg, skills=[Sk()])[1]["skill"]["same"] == 1
    monkeypatch.delenv("ANDROMEDA_CAPABILITY_ROUTER", raising=False)
    assert service.enabled() is True        # unificado con agent_hook: encendido por defecto
    dec, _f, _t = router_v2.route("hola", model_by_level={"low": "a", "high": "b"}, min_level="high")
    assert dec.level == "high" and "mínimo high" in dec.reason
