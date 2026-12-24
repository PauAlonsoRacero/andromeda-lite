"""Lote BANCO-RAPIDO-CLASES · tres clases de modelo EN PRODUCCIÓN (backend/app/core/model_class.py).

  · «adaptado»   (Adaptado a Andromeda): verificado por el banco/sonda por encima del umbral, con perfil aplicado;
  · «compatible» (Compatible sin adaptar): puede usar herramientas (declara «tools» o structured viable) pero sin verificar o bajo umbral;
  · «solo_chat»  (Solo chat): medido que no puede usar herramientas (cribado fallido / ningún modo viable).
Cada clase lleva origen y fecha y CADUCA si cambia el digest del modelo en Ollama o la versión del harness. Efecto: «solo_chat» → el
agente no recibe herramientas (aviso `model_chat_only` con sugerencias); la API de modelos existente incluye la clase (aditivo)."""
import json
import re
import time
from pathlib import Path

from app.agent.loop import ModelReply

RAIZ = Path(__file__).resolve().parents[1]
FE = RAIZ / "frontend" / "src"


def _clase(clase, digest="sha256:a", hv=None, **kw):
    from app.core import model_class as mc
    return {"clase": clase, "fecha": "2026-11-25T10:00:00", "origen": "banco:rapido", "digest": digest,
            "harness_version": hv or mc.HARNESS_VERSION, "modo": "native", "motivo": "prueba", **kw}


# ── regla ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_sin_medir_es_compatible_si_declara_o_no_declara():
    from app.core import model_class as mc
    r = mc.classify("m", ["completion", "tools"], data={})
    assert r["class"] == "compatible" and r["source"] == "declared" and r["verify"] is True
    r = mc.classify("m", ["completion"], data={})        # sin «tools» y sin medir: structured sin verificar (decisión documentada)
    assert r["class"] == "compatible" and r["declared_tools"] is False
    assert mc.classify("m", None, data={})["class"] == "compatible"


def test_registro_vigente_manda_y_caduca_por_digest_o_harness():
    from app.core import model_class as mc
    d = {"m": {"harness": {"clase": _clase("adaptado")}}}
    r = mc.classify("m", ["tools"], data=d, digest="sha256:a")
    assert r["class"] == "adaptado" and r["source"] == "bench" and r["date"] and r["expired"] is None and r["verify"] is False
    assert mc.classify("m", ["tools"], data=d, digest=None)["class"] == "adaptado"          # sin Ollama no se invalida
    r = mc.classify("m", ["tools"], data=d, digest="sha256:b")
    assert r["class"] == "compatible" and r["expired"] == "digest" and r["verify"] is True
    d = {"m": {"harness": {"clase": _clase("adaptado", hv="viejo")}}}
    r = mc.classify("m", ["tools"], data=d, digest="sha256:a")
    assert r["class"] == "compatible" and r["expired"] == "harness"


def test_solo_chat_medido_y_legado_del_banco():
    from app.core import model_class as mc
    d = {"m": {"harness": {"clase": _clase("solo_chat", motivo="cribado fallido en native y structured")}}}
    assert mc.classify("m", ["completion"], data=d, digest="sha256:a")["class"] == "solo_chat"
    # legado (banco aplicado antes de este lote): ningún modo sirve → solo chat; verificado → adaptado
    d = {"m": {"harness": {"medido": {"native": {"exito": 0.1, "n": 60}, "structured": {"exito": 0.2, "n": 60}}}}}
    assert mc.classify("m", ["tools"], data=d)["class"] == "solo_chat"
    d = {"m": {"harness": {"medido": {"native": {"exito": 0.95, "n": 60}}, "ajustes": {"tool_mode": {"valor": "native"}}}}}
    r = mc.classify("m", ["tools"], data=d)
    assert r["class"] == "adaptado" and r["source"] == "bench"


def test_clase_desde_medida_umbral_ic_y_modo():
    from app.core import model_class as mc
    med = {"native": {"cribado": False}, "structured": {"cribado": False}}
    assert mc.clase_desde_medida(med, declared_tools=True)["clase"] == "solo_chat"
    med = {"native": {"cribado": True, "tools": [18, 20], "code": [5, 6]}, "structured": {"cribado": True, "tools": [16, 20], "code": [3, 6]}}
    r = mc.clase_desde_medida(med, declared_tools=True)
    assert r["clase"] == "adaptado" and r["modo"] == "native" and r["modo_code"] == "native"
    assert r["medidas"]["native"]["tools"]["ic95"][0] < 0.9 < r["medidas"]["native"]["tools"]["ic95"][1]
    med = {"native": {"cribado": True, "tools": [14, 20], "code": [6, 6]}}
    r = mc.clase_desde_medida(med, declared_tools=True)
    assert r["clase"] == "compatible" and "umbral" in r["motivo"]
    med = {"native": {"cribado": True, "tools": [20, 20]}}
    assert mc.clase_desde_medida(med, declared_tools=True)["clase"] == "compatible"          # code sin medir: no se adapta a ciegas
    # nunca native a quien no declara «tools»
    med = {"native": {"cribado": True, "tools": [20, 20], "code": [6, 6]}, "structured": {"cribado": True, "tools": [18, 20], "code": [5, 6]}}
    assert mc.clase_desde_medida(med, declared_tools=False)["modo"] == "structured"


def test_umbral_configurable(monkeypatch):
    from app.core import model_class as mc
    med = {"native": {"cribado": True, "tools": [14, 20], "code": [6, 6]}}
    monkeypatch.setenv("ANDROMEDA_CLASE_UMBRAL_TOOLS", "0.6")
    assert mc.umbrales()["tools"] == 0.6
    assert mc.clase_desde_medida(med, declared_tools=True)["clase"] == "adaptado"
    monkeypatch.setenv("ANDROMEDA_CLASE_UMBRAL_TOOLS", "xx")              # valor inválido → por defecto
    assert mc.umbrales()["tools"] == mc.UMBRALES["tools"]


def test_registrar_escribe_atomico_y_aplica_el_modo(tmp_path):
    from app.core import model_class as mc
    from app.core import tool_profile as tp
    p = tmp_path / "model_profiles.json"
    p.write_text(json.dumps({"m": {"probe_version": 0, "otro": 1}}), encoding="utf-8")
    mc.registrar(p, "m", _clase("adaptado", modo="structured"))
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["m"]["otro"] == 1 and d["m"]["harness"]["clase"]["clase"] == "adaptado"
    assert tp.resolve("m", ["tools"], path=p)["mode"] == "structured"          # perfil aplicado: el bucle usa el modo verificado
    # un ajuste del banco completo aplicado a mano NO se pisa
    d["m"]["harness"]["ajustes"]["tool_mode"] = {"valor": "native", "motivo": "banco completo"}
    p.write_text(json.dumps(d), encoding="utf-8")
    mc.registrar(p, "m", _clase("adaptado", modo="structured"))
    assert json.loads(p.read_text(encoding="utf-8"))["m"]["harness"]["ajustes"]["tool_mode"]["valor"] == "native"


def test_sugerencias_de_modelos_adaptados():
    from app.core import model_class as mc
    d = {"a": {"harness": {"clase": _clase("adaptado")}}, "b": {"harness": {"clase": _clase("compatible")}}}
    assert mc.sugerencias(d, instalados=["a", "b", "c"]) == ["a"]


# ── rutas ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _app(tmp_path, monkeypatch, caps, perfiles=None, digest="sha256:a"):
    import app.routes.agent as ar
    from app.core import model_class as mc
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "w"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    (tmp_path / "w").mkdir(exist_ok=True)
    (tmp_path / "d").mkdir(exist_ok=True)
    if perfiles is not None:
        (tmp_path / "d" / "model_profiles.json").write_text(json.dumps(perfiles), encoding="utf-8")
    vistos: list = []

    async def chat(msgs, opts):
        vistos.append(opts)
        return ModelReply("Hola, solo puedo conversar.")

    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: chat)

    async def _caps(*a, **k):
        return caps

    async def _dig(base, model):
        return digest
    monkeypatch.setattr(ar, "model_capabilities", _caps)
    monkeypatch.setattr(mc, "digest_of", _dig)
    from fastapi.testclient import TestClient

    from app import create_app
    return TestClient(create_app()), vistos


def _esperar(c, jid):
    fin = time.time() + 10
    while time.time() < fin:
        p = c.get(f"/api/agent/jobs/{jid}").json()
        if p["status"] in ("done", "error", "cancelled"):
            return p
        time.sleep(0.05)
    raise AssertionError("el trabajo no terminó")


def test_solo_chat_el_bucle_no_recibe_herramientas(tmp_path, monkeypatch):
    from app.agent.capabilities import ModelCaps
    perf = {"m": {"harness": {"clase": _clase("solo_chat", motivo="cribado fallido")}}, "bueno": {"harness": {"clase": _clase("adaptado")}}}
    c, vistos = _app(tmp_path, monkeypatch, ModelCaps(tools=False, raw=("completion",)), perf)
    with c:
        j = c.post("/api/agent/jobs", json={"model": "m", "messages": [{"role": "user", "content": "crea a.txt"}]}).json()
        assert j["model_class"] == "solo_chat"
        p = _esperar(c, j["job_id"])
        assert vistos and all(not o.get("tools") and not o.get("format") for o in vistos)
        avisos = [e for e in p["events"] if e.get("type") == "warning" and e.get("key") == "model_chat_only"]
        assert avisos and avisos[0]["suggestions"] == ["bueno"]


def test_adaptado_y_compatible_si_reciben_herramientas(tmp_path, monkeypatch):
    from app.agent.capabilities import ModelCaps
    perf = {"m": {"harness": {"clase": _clase("adaptado")}}}
    c, vistos = _app(tmp_path, monkeypatch, ModelCaps(tools=True, raw=("completion", "tools")), perf)
    with c:
        j = c.post("/api/agent/jobs", json={"model": "m", "messages": [{"role": "user", "content": "hola"}]}).json()
        assert j["model_class"] == "adaptado"
        _esperar(c, j["job_id"])
        assert any(o.get("tools") for o in vistos)
        j = c.post("/api/agent/jobs", json={"model": "nuevo", "messages": [{"role": "user", "content": "hola"}]}).json()
        assert j["model_class"] == "compatible"


def test_caducada_por_digest_vuelve_a_dar_herramientas(tmp_path, monkeypatch):
    from app.agent.capabilities import ModelCaps
    perf = {"m": {"harness": {"clase": _clase("solo_chat")}}}
    c, vistos = _app(tmp_path, monkeypatch, ModelCaps(tools=True, raw=("completion", "tools")), perf, digest="sha256:nuevo")
    with c:
        j = c.post("/api/agent/jobs", json={"model": "m", "messages": [{"role": "user", "content": "hola"}]}).json()
        assert j["model_class"] == "compatible"
        _esperar(c, j["job_id"])
        assert any(o.get("tools") for o in vistos)


def test_reliability_varios_modelos_incluye_la_clase(tmp_path, monkeypatch):
    from app.agent.capabilities import ModelCaps
    perf = {"a": {"harness": {"clase": _clase("adaptado")}}, "s": {"harness": {"clase": _clase("solo_chat")}}}
    c, _ = _app(tmp_path, monkeypatch, ModelCaps(tools=True, raw=("tools",)), perf)
    with c:
        lab = c.get("/api/agent/reliability", params={"models": "a,s,n"}).json()["labels"]
        assert lab["a"]["class"] == "adaptado" and lab["s"]["class"] == "solo_chat" and lab["n"]["class"] == "compatible"
        assert {"status", "mode", "source"} <= set(lab["a"])                       # contrato anterior intacto
        r = c.get("/api/agent/reliability", params={"model": "a"}).json()
        assert r["model_class"]["class"] == "adaptado" and "tools_label" in r


def test_models_ollama_incluye_clases_sin_romper_el_contrato(tmp_path, monkeypatch):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_harness_multi import FakeOllama
    f = FakeOllama()
    try:
        perf = {"bueno:1b": {"harness": {"clase": _clase("adaptado", digest=None)}}}
        monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
        monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
        (tmp_path / "d").mkdir()
        (tmp_path / "d" / "model_profiles.json").write_text(json.dumps(perf), encoding="utf-8")

        async def _res(url):
            return f.url
        monkeypatch.setattr("app.ollama_resolver.resolve_ollama_url", _res)
        from fastapi.testclient import TestClient

        from app import create_app
        with TestClient(create_app()) as c:
            j = c.get("/api/models/ollama").json()
            assert j["reachable"] and "bueno:1b" in j["models"] and isinstance(j["models"][0], str)
            assert j["classes"]["bueno:1b"]["class"] == "adaptado"
            assert j["classes"]["jsonroto:1b"]["class"] == "compatible"
    finally:
        f.cerrar()


def test_verificar_ahora_lanza_el_perfil_rapido_en_segundo_plano(tmp_path, monkeypatch):
    from app.agent.capabilities import ModelCaps
    from app.core import model_class as mc
    c, _ = _app(tmp_path, monkeypatch, ModelCaps(tools=True, raw=("tools",)), {})
    llamadas = []

    async def runner(base, model, *, perfil, log=None):
        llamadas.append((model, perfil))
        return _clase("adaptado", digest="sha256:a")
    monkeypatch.setattr(mc, "_verificar_runner", runner)
    with c:
        r = c.post("/api/agent/reliability", json={"model": "m", "perfil": "rapido"})
        assert r.status_code == 200 and r.json()["status"] == "running"
        fin = time.time() + 10
        while time.time() < fin and c.get("/api/agent/reliability", params={"model": "m"}).json().get("status") == "running":
            time.sleep(0.05)
        assert llamadas == [("m", "rapido")]
        lab = c.get("/api/agent/reliability", params={"models": "m"}).json()["labels"]
        assert lab["m"]["class"] == "adaptado"
        assert c.post("/api/agent/reliability", json={"model": "m", "perfil": "otro"}).json().get("error_key") == "err.invalid_request"


# ── UI ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────
CLAVES = ["mc.adaptado", "mc.compatible", "mc.solo_chat", "mc.s_adaptado", "mc.s_compatible", "mc.s_solo_chat", "mc.chat_only_note",
          "mc.compat_note", "mc.verify", "mc.verifying", "mc.expired", "mc.suggest"]


def test_claves_en_los_seis_idiomas_sin_emoji():
    for lang in ("es", "en", "ca", "fr", "de", "zh"):
        txt = (FE / "i18n" / f"{lang}.js").read_text(encoding="utf-8")
        for k in CLAVES:
            m = re.search(rf"'{re.escape(k)}'\s*:\s*(['\"])(.*?)\1", txt)
            assert m and m.group(2).strip(), (lang, k)
            assert not re.search("[\U0001F300-\U0001FAFF☀-➿]", m.group(2)), (lang, k)


def test_ui_muestra_la_clase_en_modelos_explorador_y_selector():
    lib = (FE / "lib" / "modelClass.js").read_text(encoding="utf-8")
    assert "agrupar" in lib and "solo_chat" in lib
    # El selector rediseñado (UI7) solo muestra nivel y modelo; la clase se ve en Modelos y en el explorador.
    mp = (FE / "components" / "ModelsPanel.jsx").read_text(encoding="utf-8")
    assert "classes" in mp and "ModelClassBadge" in mp
    me = (FE / "components" / "ModelExplorer.jsx").read_text(encoding="utf-8")
    assert "ModelClassBadge" in me
    mr = (FE / "components" / "ModelReliability.jsx").read_text(encoding="utf-8")
    assert "export function ModelClassBadge" in mr and "perfil: 'rapido'" in mr and "mc.verify" in mr
