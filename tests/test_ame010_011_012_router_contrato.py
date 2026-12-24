"""AME-010/011/012: contrato de decide_power→v2, requisitos duros/no_viable, config del router robusta."""
import json

from app.core.linear_orchestrator import decide_power
from app.core.routing import contract, difficulty, policy, route
from app.core.routing.features import extract
from app.core.routing.requirements import NoViable, eligible

V2 = {**policy.DEFAULTS, "v2": True}
CAPS = {"m-low": {"vision": False, "tools": True, "ctx_max": 4000}, "m-mid": {"vision": False, "tools": True, "ctx_max": 8000},
        "m-high": {"vision": True, "tools": True, "ctx_max": 32000}, "m-ultra": {"vision": True, "tools": False, "ctx_max": 32000}}
MBL = {"low": "m-low", "mid": "m-mid", "high": "m-high", "ultra": "m-ultra"}


def _cfg(monkeypatch, cfg):
    monkeypatch.setattr(policy, "load", lambda path=None: dict(cfg))


# ---------- AME-010 ----------
def test_decide_power_pasa_ids_reales_y_capacidades(monkeypatch):
    _cfg(monkeypatch, V2)
    d = decide_power("describe la imagen", hardware_max_level="ultra", model_by_level=MBL, caps=lambda m: CAPS[m], images=1)
    assert d.level in ("high", "ultra") and d.no_viable is None            # low/mid sin visión quedan fuera
    assert "requisitos" in d.reason and "m-low" in d.reason


def test_decide_power_sin_contexto_se_comporta_como_antes(monkeypatch):
    _cfg(monkeypatch, V2)
    d = decide_power("hola", available_levels={"low", "high"})
    assert d.level in ("low", "high") and d.no_viable is None


def test_v1_baseline_intacto_y_sombra_no_cambia_decision(monkeypatch):
    prompt = "refactoriza esta función y analiza a fondo la arquitectura"
    _cfg(monkeypatch, {**policy.DEFAULTS, "v2": False})
    base = decide_power(prompt, hardware_max_level="ultra")
    contract.SHADOW.clear()
    _cfg(monkeypatch, {**policy.DEFAULTS, "v2": False, "shadow": True})
    n = {"c": 0}
    import app.core.routing as R
    orig = R.route

    def contado(*a, **k):
        n["c"] += 1
        return orig(*a, **k)
    monkeypatch.setattr(R, "route", contado)
    d = decide_power(prompt, hardware_max_level="ultra", model_by_level=MBL, caps=lambda m: CAPS[m], images=0)
    assert (d.level, d.score, d.reason) == (base.level, base.score, base.reason)
    assert n["c"] == 1                                                      # una sola pasada v2 (sin doble inferencia)
    assert d.shadow and d.shadow["v1"] == base.level and "loaded_model" in d.shadow["missing_fields"]
    assert contract.SHADOW[-1] is d.shadow


def test_sombra_apagada_por_defecto(monkeypatch):
    _cfg(monkeypatch, {**policy.DEFAULTS, "v2": False})
    assert decide_power("hola").shadow is None


def test_snapshot_caps_lee_una_vez_y_tolera_fallos():
    llamadas = []

    def fn(m):
        llamadas.append(m)
        if m == "roto":
            raise RuntimeError
        return {"vision": True}
    s = contract.snapshot_caps({"low": "a", "mid": "a", "high": "roto"}, fn)
    assert s("a") == {"vision": True} and s("roto") == {} and s("a") == {"vision": True}
    assert sorted(llamadas) == ["a", "roto"]


# ---------- AME-011 ----------
def test_contexto_incluye_historial_esquemas_y_salida_reservada():
    f = extract("hola")
    caps = lambda m: {"ctx_max": 1000}                                      # noqa: E731
    assert eligible({"low": "x"}, f, caps)[0] == {"low": "x"}
    assert eligible({"low": "x"}, f, caps, needed_tokens=900, reserved_output=0)[0] == {}   # >80 %
    assert eligible({"low": "x"}, f, caps, needed_tokens=500, reserved_output=450)[0] == {"low": "x"}   # con salida reservada, tope = contexto completo
    assert eligible({"low": "x"}, f, caps, needed_tokens=500, reserved_output=600)[0] == {}


def test_contexto_se_aplica_sin_imagen_ni_herramientas():
    dec, _f, tr = route("hola", model_by_level=MBL, caps=lambda m: CAPS[m], cfg=V2, tool_schema_tokens=7600, reserved_output=500)
    assert any("m-low" in x for x in tr["descartados"]) and any("m-mid" in x for x in tr["descartados"])
    assert dec.level in ("high", "ultra")


def test_historial_cuenta_para_el_contexto():
    hist = ["palabra " * 400] * 5
    _d, _f, tr = route("hola", model_by_level=MBL, caps=lambda m: CAPS[m], cfg=V2, history=hist)
    assert tr["contexto_necesario"] > 1000 and any("m-low" in x for x in tr["descartados"])


def test_no_viable_tipado_si_capacidad_vacia():
    sin_vision = {"low": "m-low", "mid": "m-mid"}
    dec, _f, tr = route("describe la imagen", model_by_level=sin_vision, caps=lambda m: CAPS[m], images=1, cfg=V2, strict=True)
    assert dec.level == "" and isinstance(dec.no_viable, NoViable)
    assert len(dec.no_viable.reasons) == 2 and tr["no_viable"]["kind"] == "no_viable"


def test_no_viable_si_hardware_y_suelo_no_se_cruzan():
    dec, *_ = route("hola", model_by_level=MBL, hardware_max_level="mid", min_level="high", cfg=V2, strict=True)
    assert dec.level == "" and dec.no_viable.hardware_max_level == "mid" and dec.no_viable.min_level == "high"
    assert any("tope de hardware" in r for r in dec.no_viable.reasons)


def test_hardware_ya_no_se_viola_al_buscar_disponible():
    # antes: nivel deseado > tope y solo 'ultra' existe → _nearest_available devolvía ultra pese al tope
    dec, *_ = route("demuestra este teorema paso a paso", model_by_level={"ultra": "u"}, hardware_max_level="mid", cfg=V2, strict=True)
    assert dec.level == "" and dec.no_viable
    legado, *_ = route("demuestra este teorema paso a paso", model_by_level={"ultra": "u"}, hardware_max_level="mid", cfg=V2)
    assert legado.level == "ultra"                                         # sin strict: comportamiento anterior


def test_suelo_se_respeta_entre_viables():
    dec, *_ = route("hola", model_by_level={"low": "a", "mid": "b", "ultra": "c"}, min_level="high", cfg=V2, strict=True)
    assert dec.level == "ultra"


def test_decide_power_no_viable_propaga(monkeypatch):
    _cfg(monkeypatch, V2)
    d = decide_power("mira esto", model_by_level={"low": "m-low"}, caps=lambda m: CAPS[m], images=1)
    assert d.level == "" and d.no_viable.reasons


# ---------- AME-012 ----------
def test_audit_marca_no_operativo_lo_no_consumido():
    a = policy.audit({"v2": False, "thresholds": {}, "swap_margin": 0.1, "routes": [], "complexity": {"enabled": False, "foo": 1,
                      "long_context": {"enabled": False, "xx": 1}}, "otro": 3})
    assert "swap_margin" in a["no_operativos"]
    assert set(a["operativos"]) == {"v2", "thresholds", "routes", "complexity"}
    assert a["desconocidos"] == ["complexity.foo", "complexity.long_context.xx", "otro"]


def test_yaml_malformado_usa_ultima_valida(tmp_path):
    f = tmp_path / "r.yaml"
    f.write_text("v2: true\nthresholds: {mid: 0.3, high: 0.5, ultra: 0.7}\n")
    assert policy.load(f)["thresholds"]["mid"] == 0.3
    f.write_text("v2: [sin cerrar\n  : :\n")
    cfg = policy.load(f)                                                    # no lanza
    assert cfg["v2"] is True and cfg["thresholds"]["mid"] == 0.3
    assert any("malformado" in w and "última configuración válida" in w for w in policy.load_warnings())


def test_yaml_malformado_sin_previa_usa_fabrica(tmp_path):
    f = tmp_path / "nuevo.yaml"
    f.write_text("a: [\n")
    assert policy.load(f)["v2"] is False and policy.load_warnings()


def test_raiz_no_mapa_y_umbrales_invalidos(tmp_path):
    f = tmp_path / "l.yaml"
    f.write_text("- 1\n- 2\n")
    assert policy.load(f)["thresholds"] == policy.DEFAULTS["thresholds"] and policy.load_warnings()
    g = tmp_path / "t.yaml"
    g.write_text("thresholds: {mid: 0.9, high: 0.1, ultra: 0.2}\n")
    cfg = policy.load(g)
    assert cfg["thresholds"] == policy.DEFAULTS["thresholds"] and any("thresholds" in w for w in policy.load_warnings())
    assert policy.level_for(0.3, cfg) == "mid"


def test_decide_power_sobrevive_a_yaml_roto(monkeypatch, tmp_path):
    f = tmp_path / "routing.yaml"
    f.write_text("v2: [roto\n")
    monkeypatch.setattr(policy, "RAIZ", tmp_path)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "routing.yaml").write_text("v2: [roto\n")
    assert decide_power("hola").level in ("low", "mid", "high", "ultra")


def test_knn_se_invalida_por_firma(tmp_path, monkeypatch):
    ej = tmp_path / "ej.jsonl"
    monkeypatch.setattr(difficulty, "EJEMPLOS", (ej,))
    monkeypatch.setattr(difficulty, "_EX", None)
    monkeypatch.setattr(difficulty, "_EX_FIRMA", None)
    assert difficulty.knn("compilador de lenguajes formales") == (None, 0.0)
    ej.write_text(json.dumps({"prompt": "compilador de lenguajes formales", "difficulty": 0.9}) + "\n")
    assert difficulty.knn("compilador de lenguajes formales")[0] == 0.9
    ej.write_text(json.dumps({"prompt": "compilador de lenguajes formales", "difficulty": 0.25}) + "\n")   # distinto tamaño: la firma es (mtime_ns, tamaño)
    assert difficulty.knn("compilador de lenguajes formales")[0] == 0.25
    ej.write_text("")
    assert difficulty.knn("compilador de lenguajes formales") == (None, 0.0)
