"""NEW-31 · router por complejidad: confianza del estimador, juez local acotado, escalado sin bucles, privacidad > coste,
contexto largo solo autorizado, y comparación medida con y sin router en el mismo corpus (proxy declarado)."""
from app.core.routing import complexity, policy, route

CFG = {**policy.DEFAULTS, "v2": True, "complexity": {"enabled": True}}
CLAVE = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAA\n-----END OPENSSH PRIVATE KEY-----"


def test_estimador_simple_y_dificil():
    e = complexity.estimate("hola", CFG)
    assert e.level == "low" and e.confidence > 0.5 and not e.escalated
    d = complexity.estimate("Diseña e implementa en Python un planificador distribuido con consenso Raft, tolerancia a "
                            "particiones y pruebas de propiedades; analiza la complejidad y demuestra la corrección.", CFG)
    assert complexity.LEVELS.index(d.level) >= complexity.LEVELS.index("high")


def test_confianza_baja_en_un_umbral_sube_un_nivel(monkeypatch):
    from app.core.routing import difficulty
    monkeypatch.setattr(difficulty, "score", lambda p: (0.50, "fijo"))       # justo en el umbral high
    e = complexity.estimate("x", CFG)
    assert e.confidence == 0.0 and e.escalated and e.level == "ultra"
    monkeypatch.setattr(difficulty, "score", lambda p: (0.40, "fijo"))       # lejos de umbrales: no se toca
    e = complexity.estimate("x", CFG)
    assert e.level == "mid" and not e.escalated


def test_umbrales_configurables(monkeypatch):
    from app.core.routing import difficulty
    monkeypatch.setattr(difficulty, "score", lambda p: (0.40, "fijo"))
    otro = {**CFG, "thresholds": {"mid": 0.1, "high": 0.3, "ultra": 0.9}}
    assert complexity.estimate("x", otro).level == "high"
    sin_escalar = {**CFG, "complexity": {"enabled": True, "low_confidence": 0.0}}
    monkeypatch.setattr(difficulty, "score", lambda p: (0.50, "fijo"))
    assert complexity.estimate("x", sin_escalar).level == "high"


def test_juez_local_solo_en_lo_dudoso_y_acotado(monkeypatch):
    from app.core.routing import difficulty
    llamadas = []

    def juez(p):
        llamadas.append(p)
        return "ultra"
    monkeypatch.setattr(difficulty, "score", lambda p: (0.10, "fijo"))       # claro: no se consulta
    assert complexity.estimate("x", CFG, judge=juez).level == "low" and llamadas == []
    monkeypatch.setattr(difficulty, "score", lambda p: (0.21, "fijo"))       # dudoso (umbral mid 0.22)
    e = complexity.estimate("x", CFG, judge=juez)
    assert len(llamadas) == 1 and e.judged and e.level == "mid"              # pidió ultra, se acota a ±1 de low

    def roto(p):
        raise RuntimeError("caído")
    e = complexity.estimate("x", CFG, judge=roto)
    assert not e.judged and e.level == "mid" and e.escalated                 # juez caído: reglas + escalado por confianza


def test_el_escalado_no_entra_en_bucles():
    cfg = {"complexity": {"max_escalations": 10}}                            # aunque se pida más, tope duro 2
    probados, lvl = [], "low"
    while True:
        sig = complexity.escalate(lvl, 0.0, history=probados, cfg=cfg)
        if sig is None:
            break
        assert complexity.LEVELS.index(sig) > complexity.LEVELS.index(lvl) and sig not in probados
        probados.append(lvl)
        lvl = sig
    assert len(probados) == 2 and lvl == "high"
    assert complexity.escalate("ultra", 0.0) is None                         # arriba del todo no hay a dónde ir
    assert complexity.escalate("low", 0.9) is None                           # respuesta con buena confianza: no se escala
    assert complexity.escalate("low", 0.0, available={"low", "high"}) == "high"


def test_route_v2_integra_la_confianza_y_respeta_el_maximo_explicito(monkeypatch):
    from app.core.routing import difficulty
    monkeypatch.setattr(difficulty, "score", lambda p: (0.50, "fijo"))
    dec, _f, t = route("cuéntame algo", cfg=CFG)
    assert "complejidad:" in dec.reason and t["complexity"]["escalated"]
    apagado, _f, _t = route("cuéntame algo", cfg={**policy.DEFAULTS, "v2": True})
    assert "complejidad:" not in apagado.reason                              # apagado por defecto: v2 igual que antes


def _remoto(m):
    return m.startswith("nube/")


def test_la_privacidad_prevalece_sobre_el_coste():
    niveles = {"low": "nube/barato", "mid": "qwen3:8b", "high": "qwen3:14b"}
    p = complexity.plan_target(f"revisa {CLAVE}", level="low", model_by_level=niveles, is_remote=_remoto, cfg=CFG)
    assert p["model"] == "qwen3:8b" and p["remote"] is False and "privacidad" in p["reason"]
    p = complexity.plan_target("hola", level="low", model_by_level=niveles, is_remote=_remoto, cfg=CFG)
    assert p["model"] == "nube/barato"                                       # neutro: el usuario lo declaró y confirmó
    p = complexity.plan_target(CLAVE, level="low", model_by_level={"low": "nube/barato"}, is_remote=_remoto, cfg=CFG)
    assert p["model"] is None and p["error_key"] == "err.sensitive_local_only"


def test_documento_largo_solo_a_contexto_largo_autorizado_y_no_privado():
    cfg = {**CFG, "complexity": {"enabled": True, "long_context": {"enabled": True, "min_tokens": 1000, "model": "nube/largo-128k"}}}
    doc = "Informe trimestral del proyecto. " * 400
    niveles = {"high": "qwen3:14b"}
    p = complexity.plan_target(doc, level="high", model_by_level=niveles, is_remote=_remoto, cfg=cfg, remote_ids={"nube"})
    assert p["model"] == "nube/largo-128k" and p["remote"]
    p = complexity.plan_target(doc + CLAVE, level="high", model_by_level=niveles, is_remote=_remoto, cfg=cfg, remote_ids={"nube"})
    assert p["model"] == "qwen3:14b" and "privado" in p["reason"]
    p = complexity.plan_target(doc, level="high", model_by_level=niveles, is_remote=_remoto, cfg=cfg, remote_ids=set())
    assert p["model"] == "qwen3:14b"                                         # sin proveedor remoto confirmado
    p = complexity.plan_target(doc, level="high", model_by_level=niveles, is_remote=_remoto, cfg=CFG, remote_ids={"nube"})
    assert p["model"] == "qwen3:14b"                                         # sin autorización explícita (apagado)
    p = complexity.plan_target("corto", level="high", model_by_level=niveles, is_remote=_remoto, cfg=cfg, remote_ids={"nube"})
    assert p["model"] == "qwen3:14b"


def test_comparacion_con_y_sin_router_en_el_mismo_corpus():
    from eval import routing_eval as re_
    _, res = re_.run(re_.load())
    for n in ("siempre-ultra", "siempre-low", "v2", "v2+complejidad"):
        assert {"calidad_%", "coste_medio", "lat_mediana_ms", "lat_p95_ms", "escaladas_%"} <= set(res[n]), n
    cx, v2, ultra = res["v2+complejidad"], res["v2"], res["siempre-ultra"]
    assert cx["calidad_%"] >= v2["calidad_%"]                               # la confianza no empeora la calidad proxy
    assert cx["coste_medio"] < ultra["coste_medio"] / 2                      # y cuesta mucho menos que «siempre ultra»
    assert 0 < cx["escaladas_%"] < 25                                        # escala poco y de forma acotada


def test_apagado_por_defecto_en_la_configuracion():
    assert complexity.settings(policy.load())["enabled"] is False
    assert complexity.settings(policy.load())["long_context"]["enabled"] is False
