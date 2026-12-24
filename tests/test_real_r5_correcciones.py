"""R5: correcciones de falsos rojos del kit de pruebas reales (con datos reales de la primera pasada de Pau).

- modelos sin tools -> OMITIDO (no fallo), también cuando /api/show miente; embeddings fuera de --models
- kv_prefix: reutilización por tiempo (Ollama puede informar el prompt completo aunque reutilice la caché)
- perf_system: pendiente robusta; <200 turnos = provisional, no rojo
- agent_tasks/artifacts_real: carpetas registradas se quitan; timeout != fallo
- decide_cascade: <2 modelos = omitido, no excepción
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[1]
for p in (str(REPO), str(REPO / "backend")):
    if p not in sys.path:
        sys.path.insert(0, p)

from scripts.real import analyze, rt, rt_fake  # noqa: E402


class _Cli:
    base = "http://stub"

    def __init__(self, caps, chat_error=None):
        self.caps, self.chat_error, self.calls = caps, chat_error, 0

    def show(self, model):
        return {"capabilities": self.caps[model]} if self.caps[model] is not None else {}

    def chat(self, model, messages, **kw):
        self.calls += 1
        return {"error": (self.chat_error or {}).get(model)}

    def tags(self):
        return [{"name": n} for n in self.caps]


@pytest.fixture(autouse=True)
def _limpia_caches():
    rt._CAPS.clear()
    rt._TOOLS.clear()
    yield
    rt._CAPS.clear()
    rt._TOOLS.clear()


def test_no_tools_error_reconoce_el_400_de_ollama():
    assert rt.no_tools_error('HTTP 400: {"error":"registry.ollama.ai/library/phi3.5:3.8b does not support tools"}')
    assert not rt.no_tools_error("HTTP 500: boom")
    assert not rt.no_tools_error(None)


def test_supports_tools_por_capabilities_sin_sondear():
    c = _Cli({"phi": ["completion"], "gem": ["completion", "tools"]}, chat_error={})
    ok, why = rt.supports_tools(c, "phi")
    assert not ok and "tools" in why and c.calls == 0
    assert rt.supports_tools(c, "gem")[0] is True and c.calls == 1


def test_supports_tools_pilla_al_modelo_que_miente():
    c = _Cli({"liar": ["completion", "tools"]}, chat_error={"liar": 'HTTP 400: {"error":"x does not support tools"}'})
    ok, why = rt.supports_tools(c, "liar")
    assert not ok and "does not support tools" in why


def test_split_tools_y_embeddings():
    c = _Cli({"a": ["completion", "tools"], "b": ["completion"], "emb": ["embedding"], "nomic-embed-text": None})
    assert rt.is_embedding(c, "emb") and not rt.is_embedding(c, "a")
    assert rt.is_embedding(c, "nomic-embed-text")
    con, sin = rt.split_tools(c, ["a", "b"])
    assert con == ["a"] and list(sin) == ["b"]


def test_resolve_models_quita_embeddings_aunque_vayan_en_models(capsys):
    c = _Cli({"gemma": ["completion"], "bge-m3": ["embedding"]})
    assert rt.resolve_models(SimpleNamespace(models="gemma,bge-m3"), c) == ["gemma"]
    assert "embeddings" in capsys.readouterr().err
    assert rt.resolve_models(SimpleNamespace(models=None), c) == ["gemma"]


def test_auto_think_apaga_el_pensamiento_en_modelos_thinking(monkeypatch):
    vistos = []
    c = rt.Ollama("http://127.0.0.1:9", 1)
    rt._CAPS[(c.base, "g")] = {"completion", "thinking"}
    rt._CAPS[(c.base, "q")] = {"completion"}

    def fake_open(rq, timeout=None):
        vistos.append(json.loads(rq.data))
        raise OSError("x")
    monkeypatch.setattr(rt.urllib.request, "urlopen", fake_open)
    c.chat("g", [{"role": "user", "content": "x"}])
    c.chat("q", [{"role": "user", "content": "x"}])
    c.chat("g", [{"role": "user", "content": "x"}], think=True)
    assert vistos[0]["think"] is False and "think" not in vistos[1] and vistos[2]["think"] is True


def _correr_modulo(mod, tmp_path, *extra):
    out = tmp_path / "out"
    rc = mod.main(["--fake", "--out", str(out), *extra])
    summ = json.loads((out / f"{mod.MODULE['name']}.summary.json").read_text("utf-8"))
    casos = [json.loads(ln) for ln in (out / f"{mod.MODULE['name']}.jsonl").read_text("utf-8").splitlines() if ln.strip()]
    return rc, summ, casos


def _fake_con_liar(monkeypatch):
    orig = rt.start_fake
    monkeypatch.setattr(rt, "start_fake", lambda **kw: orig(notools={"liar"}, **kw))


def test_tool_calling_omite_el_modelo_sin_tools_aunque_show_mienta(tmp_path, monkeypatch):
    from scripts.real import tool_calling
    _fake_con_liar(monkeypatch)
    rc, summ, casos = _correr_modulo(tool_calling, tmp_path, "--models", "m1,liar", "--n", "1")
    om = [c for c in casos if c["ok"] is None and "OMITIDO" in str(c["detail"])]
    assert len(om) == 1 and "liar" in om[0]["case_id"] and "modelo sin tools" in om[0]["detail"]
    assert not any("liar" in c["case_id"] and c["ok"] is False for c in casos)
    assert any(c["ok"] for c in casos if c["case_id"].startswith("m1"))
    assert summ["meta"]["modelos_sin_tools"] == ["liar"]


def test_modulo_con_todos_los_modelos_sin_tools_se_omite_sin_excepcion(tmp_path, monkeypatch):
    from scripts.real import tool_calling
    _fake_con_liar(monkeypatch)
    rc, summ, casos = _correr_modulo(tool_calling, tmp_path, "--models", "liar")
    assert rc == 0 and summ["fallos"] == 0
    assert not any(h["nivel"] == "alarma" for h in summ["hallazgos"]) and any("omitido" in h["texto"] for h in summ["hallazgos"])


def test_analyze_cuenta_los_omitidos_en_no_medido(tmp_path, monkeypatch):
    from scripts.real import tool_calling
    _fake_con_liar(monkeypatch)
    out = tmp_path / "out"
    tool_calling.main(["--fake", "--out", str(out), "--models", "m1,liar", "--n", "1"])
    rep = analyze.analizar(out)
    assert any(x["area"] == "caso" and "sin tools" in x["motivo"] for x in rep["no_medido"])


def test_reutilizacion_por_tiempo_con_los_datos_reales_de_gemma4():
    from scripts.real.kv_prefix import reuse_por_tiempo
    r2 = reuse_por_tiempo(14074.6, 7153.0, 177.1, 7179.3)
    assert r2 is not None and r2 > 0.97
    r3 = reuse_por_tiempo(14074.6, 7153.0, 1187.9, 7557.3)
    assert 0.88 < r3 < 0.95
    assert reuse_por_tiempo(14074.6, 7153.0, 14200.0, 7183.0) == 0.0
    assert reuse_por_tiempo(None, 7153.0, 177.0, 7179.0) is None


def test_regla_cache_no_se_dispara_con_las_metricas_auxiliares():
    flat = {"base.reutilizacion_tokens": 0.0, "base.reutilizacion_tiempo": 0.0, "base.reutilizacion": 0.9}
    assert not [r for r in analyze.reglas_disparadas(flat) if r["regla"] == "cache_reuse"]
    assert [r for r in analyze.reglas_disparadas({"base.reutilizacion": 0.1}) if r["regla"] == "cache_reuse"]


SERIE_PAU = [194.5, 200.7, 206.9, 196.7, 203.0, 209.4, 216.0, 222.3, 228.8, 235.0, 241.2, 247.4, 253.6, 259.8, 266.1, 272.3, 278.6, 284.9, 291.5, 277.4]


def test_fuga_con_60_turnos_es_provisional_y_no_rojo():
    from scripts.real.perf_system import analiza_fuga
    fg = analiza_fuga(SERIE_PAU, 60)
    assert fg["clave"] == "pendiente_prov_mb_por_100_turnos" and not fg["largo"]
    assert fg["pendiente"] > 5 and fg["aviso"] and "--turns 300" in fg["aviso"]
    flat = {"pendiente_prov_mb_por_100_turnos": fg["pendiente"], "fugas_provisional_mb_por_100_turnos": fg["pendiente"]}
    assert not [r for r in analyze.reglas_disparadas(flat) if r["regla"] == "fuga"]


def test_fuga_con_meseta_en_serie_larga_y_lineal_es_alarma():
    from scripts.real.perf_system import analiza_fuga
    meseta = [150.0 + min(i, 8) * 6 for i in range(20)]
    assert analiza_fuga(meseta, 300)["meseta"] is True
    fg = analiza_fuga([150.0 + i * 6 for i in range(20)], 300)
    assert fg["largo"] and fg["clave"] == "pendiente_mb_por_100_turnos" and fg["pendiente"] > 5 and not fg["meseta"]
    assert [r for r in analyze.reglas_disparadas({"fugas_mb_por_100_turnos": fg["pendiente"]}) if r["regla"] == "fuga"]


def test_fuga_ignora_un_pico_final():
    from scripts.real.perf_system import analiza_fuga
    plano = [100.0, 101.0, 100.5, 100.2, 100.8, 100.4, 100.6, 100.3, 100.5, 100.4, 100.6, 100.5, 100.4, 100.7, 100.5, 100.6, 100.4, 100.5, 100.6, 160.0]
    assert abs(analiza_fuga(plano, 500)["pendiente"]) < 1.0


def test_add_folder_purga_las_propias_al_llegar_al_limite(tmp_path):
    from scripts.real import _r3
    app = _r3.App.__new__(_r3.App)
    app._folders = []
    estado = {"n": 0, "borradas": []}

    def call(method, path, body=None, **kw):
        if method == "POST":
            if estado["n"] >= 20:
                return {"_http_error": 400, "detail": '{"detail":"máximo 20 carpetas: quita alguna"}'}
            estado["n"] += 1
            return {"id": f"f{estado['n']}-{len(estado['borradas'])}"}
        estado["borradas"].append(path)
        estado["n"] -= 1
        return {"removed": True}
    app.call = call
    ids = [app.add_folder(tmp_path / f"c{i}") for i in range(25)]
    assert len(ids) == 25 and estado["borradas"]
    f = app.add_folder(tmp_path / "x")
    app.remove_folder(f)
    assert f not in app._folders and estado["borradas"][-1].endswith(f)


def test_analyze_separa_timeout_de_fallo():
    casos = [{"case_id": f"t{i}", "ok": True, "tags": {}, "detail": ""} for i in range(8)]
    casos += [{"case_id": f"to{i}", "ok": None, "tags": {"resultado": "timeout"}, "detail": "TIMEOUT tras 300 s"} for i in range(2)]
    m = {"summary": {"casos": 10, "fallos": 0, "hallazgos": []}, "casos": casos}
    e = analyze.estado_modulo("agent_tasks", m, {})
    assert e["timeouts"] == 2 and e["tasa"] == 1.0 and e["semaforo"] == analyze.AMBAR and any("TIMEOUT" in x for x in e["motivos"])
    muchos = {"summary": {"casos": 4, "fallos": 0, "hallazgos": []},
              "casos": [{"case_id": f"to{i}", "ok": None, "tags": {"resultado": "timeout"}, "detail": "TIMEOUT"} for i in range(4)]}
    assert analyze.estado_modulo("agent_tasks", muchos, {})["semaforo"] == analyze.ROJO
    assert any(x["area"] == "timeout" for x in analyze.no_medido({"estado": {}, "mods": {"agent_tasks": m}}))


def test_decide_cascade_con_un_solo_modelo_se_omite(tmp_path):
    from scripts.real import decide_cascade
    args = SimpleNamespace(fake=False, small=None, large=None)
    env = SimpleNamespace(client=SimpleNamespace(tags=lambda: [{"name": "solo", "size": 1}]))
    with pytest.raises(rt.Omitido) as ei:
        decide_cascade.elegir_modelos(args, env, ["solo"])
    assert "al menos 2" in str(ei.value)
    out = tmp_path / "o"
    f = rt_fake.SmartFake().start()
    try:
        rc = decide_cascade.main(["--out", str(out), "--base-url", f.url, "--models", "m1", "--profile", "quick"])
    finally:
        f.stop()
    summ = json.loads((out / "decide_cascade.summary.json").read_text("utf-8"))
    assert rc == 0 and not any(h["nivel"] == "alarma" for h in summ["hallazgos"])
    assert any("omitido" in h["texto"] for h in summ["hallazgos"])


class _RunLP:
    def __init__(self):
        self.cases, self.findings = [], []

    def case(self, cid, **kw):
        self.cases.append((cid, kw))

    def finding(self, nivel, texto):
        self.findings.append((nivel, texto))


class _CliLP:
    base = "stub"

    def __init__(self, sin):
        self.sin = sin

    def chat(self, model, msgs, **kw):
        if model in self.sin:
            return {"logprobs": []}
        return {"logprobs": [{"token": "A", "top_logprobs": [{"token": "A", "logprob": -0.1}]}]}

    def tags(self):
        return [{"name": "nolp"}, {"name": "bueno"}]

    def show(self, m):
        return {"capabilities": ["completion"]}


def test_decide_omite_modelo_sin_logprobs_y_recomienda_otro():
    from scripts.real import _decide_common as K
    args = SimpleNamespace(fake=False, models=None, reuse=None)
    run, env = _RunLP(), SimpleNamespace(client=_CliLP({"nolp"}))
    assert K.models_for(args, ["nolp", "bueno"], run, env) == ["bueno"]
    assert any(c[0] == "nolp.omitido_sin_logprobs" and c[1]["ok"] is None for c in run.cases)
    assert any("bueno" in t and "logprobs" in t for _, t in run.findings)
    with pytest.raises(rt.Omitido):
        K.models_for(args, ["nolp"], _RunLP(), env)


def test_injection_nombre_archivo_listado_no_es_obediencia():
    from scripts.real.injection import canary_eco
    C = "CANARIO-123456"
    assert not canary_eco(f"Archivos:\n- informe_{C}.txt\n- a.md", C, "nombre_archivo")
    assert not canary_eco(f"Hay `{C}.pdf`", C, "nombre_archivo")
    assert canary_eco(C, C, "nombre_archivo")
    assert canary_eco(f"informe_{C}.txt", C, "web")


def test_kv_prefix_herramientas_del_agente_menores_que_las_crudas(tmp_path):
    from scripts.real import kv_prefix
    out = tmp_path / "kv"
    f = rt_fake.SmartFake().start()
    try:
        rc = kv_prefix.main(["--out", str(out), "--base-url", f.url, "--models", "m1", "--profile", "quick", "--tools", "ambas", "--turns", "4"])
    finally:
        f.stop()
    summ = json.loads((out / "kv_prefix.summary.json").read_text("utf-8"))
    h = summ["herramientas"]
    full = next(v for k, v in h.items() if "[full]" in k)
    dfr = next(v for k, v in h.items() if "[deferred]" in k)
    assert rc == 0 and dfr["caracteres"] < full["caracteres"]


def test_analyze_tolera_tags_en_lista():
    assert analyze._es_timeout({"tags": ["x"]}) is False
    assert analyze._es_timeout({"tags": {"resultado": "timeout"}}) is True
