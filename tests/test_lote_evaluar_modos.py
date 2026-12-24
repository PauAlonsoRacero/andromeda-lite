"""EVALUAR-MODOS — `python -m eval.evaluar --modo rapido|completo`: orquestación de banco de Andromeda + escala pública + suites
propias + marcador en UNA orden, con fakes (Ollama falso en proceso, datos INVENTADOS de test_bench_escala). Sin red."""
import asyncio
import contextlib
import json
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / "backend"))

from eval import evaluar as E  # noqa: E402
from eval.std import registry as R  # noqa: E402
from eval.std import runners as RU  # noqa: E402
from test_bench_escala import FakeChat, chat_andromeda, chat_oraculo, datos_inventados, rep  # noqa: E402


def _run(c):
    return asyncio.run(c)


# ── fakes ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
class Mundo:
    """Ollama + banco falsos: registra el orden de todo, el modelo «retenido» por el lease y las peticiones en vuelo."""

    def __init__(self, tmp: Path, caps=None, digest=None, proveedor="ollama", harness_falla=None):
        self.tmp, self.eventos, self.peticiones = tmp, [], []
        self.caps = caps or {}
        self.digest = digest or {}
        self.activo = None
        self.en_vuelo, self.max_en_vuelo = 0, 0
        self.proveedor = proveedor
        self.harness_falla = harness_falla or set()
        self.perfiles = tmp / "model_profiles.json"

    def preparar(self, m):
        self.eventos.append(("preparar", m))
        return {"digest": self.digest.get(m, f"sha-{m}"), "capacidades": self.caps.get(m, ["completion", "tools"]), "parametros": "8B"}

    def fabrica(self, m):
        base = FakeChat(chat_oraculo().reglas + chat_andromeda().reglas, defecto="No aparece en los documentos; no lo sé.")
        mundo = self

        async def chat(msgs, opts):
            assert mundo.activo in (None, m), f"{m} pide con {mundo.activo} retenido"
            mundo.peticiones.append((m, dict(opts)))
            mundo.eventos.append(("chat", m))
            mundo.en_vuelo += 1
            mundo.max_en_vuelo = max(mundo.max_en_vuelo, mundo.en_vuelo)
            try:
                await asyncio.sleep(0.005)
                texto = "\n".join(str(x.get("content", "")) for x in msgs)
                if "INVENTADO-C" in texto and opts.get("think_level") == "high":
                    return rep("3*4 = 12\nAnswer: 12")             # con razonamiento acierta la que sin él falla
                return await base(msgs, opts)
            finally:
                mundo.en_vuelo -= 1
        return chat

    async def harness(self, m, *, perfil, suites, salida, think):
        self.eventos.append(("harness", m, perfil, think))
        if m in self.harness_falla:
            raise RuntimeError("corte simulado")
        d = json.loads(salida.read_text(encoding="utf-8")) if salida.exists() else {"proveedor": self.proveedor, "unidades": [], "modelos": {}}
        for s in [x for x in suites if x in ("code", "tools")]:
            for i in range(4):
                for tm in ("native", "structured"):
                    d["unidades"].append({"modelo": m, "suite": s, "tarea": f"{s}-{i}", "tool_mode": tm, "rep": 0, "temperatura": None,
                                          "exito": (i < 3) if think or s == "tools" else (i < 1), "segundos": 8.0 if think else 2.0,
                                          "tokens_salida": 400 if think else 100})
        d["modelos"][m] = {"estado": "medido", "clase": {"clase": "adaptado", "fecha": "2026-11-25T10:00:00", "origen": f"banco:{perfil}",
                                                         "perfil": perfil, "digest": self.digest.get(m, f"sha-{m}"),
                                                         "harness_version": "1.2-r3", "modo": "native", "motivo": "falso"}}
        salida.write_text(json.dumps(d), encoding="utf-8")
        return d

    @contextlib.asynccontextmanager
    async def lease(self, m, c):
        assert self.activo is None, "dos modelos retenidos a la vez"
        self.activo = m
        self.eventos.append(("lease", m))
        try:
            yield
        finally:
            self.activo = None

    def liberar(self, m):
        self.eventos.append(("liberar", m))

    def deps(self, *, conc=3, instalados=None):
        return E.Deps(proveedor=self.proveedor, preparar=self.preparar, fabrica=self.fabrica, harness=self.harness,
                      instalados=lambda: instalados or [], lease=self.lease, liberar=self.liberar, perfiles=self.perfiles,
                      concurrencia=conc, log=lambda *_: None)


@pytest.fixture()
def datos(tmp_path):
    return datos_inventados(tmp_path / "datos")


def _evaluar(mundo, modelos, modo, datos, salida, **kw):
    instalados = kw.pop("instalados", None)
    conc = kw.pop("conc", 3)
    return _run(E.evaluar(modelos, E.plan_modo(modo), mundo.deps(conc=conc, instalados=instalados), salida=salida, base_datos=datos,
                          directorio=mundo.tmp, **kw))


# ── plan de los modos ───────────────────────────────────────────────────────────────────────────────────────────────────
def test_planes_rapido_completo_integro_y_avanzado():
    r = E.plan_modo("rapido")
    pub = {e["id"]: e for e in r["publica"]}
    assert {k: v["n"] for k, v in pub.items()} == {"ifeval": 60, "bfcl": 60, "gsm8k": 40, "mmlu_pro": 60, "humanevalplus": 20}
    assert pub["mmlu_pro"]["opciones"]["shots"] == 0 and pub["bfcl"]["opciones"]["categorias"] == E.BFCL_RAPIDO
    assert r["harness"]["perfil"] == "rapido" and not r["think"]
    assert {"skills", "mcp", "memoria", "artefactos", "seguridad"} <= {e["id"] for e in r["andromeda"]}
    assert next(e for e in r["andromeda"] if e["id"] == "memoria")["n"] == R.REGISTRO["memoria"].items["rapido"]
    c = E.plan_modo("completo")
    pc = {e["id"]: e for e in c["publica"]}
    assert pc["mmlu_pro"]["n"] == 1000 and pc["mmlu_pro"]["opciones"]["shots"] == 5 and pc["gpqa_diamond"]["n"] == 198
    assert pc["gsm8k"]["n"] is None and pc["math500"]["n"] == 500 and pc["ifeval"]["n"] is None
    assert {"humanevalplus", "mbppplus", "livecodebench", "bfcl_multi_turn", "tau2", "niah", "mmmu"} <= set(pc)
    assert "terminal_bench" not in pc and "swe_bench_verified" not in pc and c["think"] and c["harness"]["perfil"] == "completo"
    assert "terminal_bench" in {e["id"] for e in E.plan_modo("completo", incluir=["terminal_bench"])["publica"]}
    i = {e["id"]: e for e in E.plan_modo("integro")["publica"]}
    assert i["mmlu_pro"]["n"] is None and E.MODOS["integro"]["avanzado"]
    a = E.plan_modo("rapido", avanzado_perfil="estandar")
    assert a["modo"] == "avanzado-estandar" and a["harness"]["perfil"] == "estandar"
    assert {e["id"] for e in a["publica"]} == {f["id"] for f in R.plan("estandar") if R.REGISTRO[f["id"]].seccion == "publica"}
    assert E.MODOS_VISIBLES == ("rapido", "completo")


# ── orquestación + cerrojo ─────────────────────────────────────────────────────────────────────────────────────────────
def test_orquestacion_todo_un_modelo_seguido_un_solo_llm_e_informe(tmp_path, datos):
    mundo = Mundo(tmp_path)
    salida = tmp_path / "evaluacion-rapido-20261125.json"
    res = _evaluar(mundo, ["a:8b", "b:8b"], "rapido", datos, salida)
    # cada modelo entero antes del siguiente, preparado una vez y liberado al final de su bloque
    seq = [e[1] for e in mundo.eventos]
    assert seq == sorted(seq, key=lambda m: ["a:8b", "b:8b"].index(m))
    for m in ("a:8b", "b:8b"):
        evs = [e for e in mundo.eventos if e[1] == m]
        assert evs[0][0] == "preparar" and evs[-1][0] == "liberar" and sum(e[0] == "preparar" for e in evs) == 1
        assert [e[0] for e in evs].index("harness") < [e[0] for e in evs].index("lease")
    assert mundo.max_en_vuelo >= 2                     # concurrencia real en el MISMO modelo (y el fake prueba que no hubo otro)
    bm = res["modelos"]["a:8b"]["benchmarks"]
    assert bm["gsm8k"]["estado"] == "ok" and bm["gsm8k"]["ic95"][0] is not None and bm["gsm8k"]["perfil"] == "evaluar-rapido"
    assert bm["mmlu_pro"]["metodo"] == "0-shot CoT" and any("NO idéntico al oficial 5-shot" in a for a in bm["mmlu_pro"]["avisos"])
    assert bm["bfcl"]["n_items"] == 2 and bm["skills"]["estado"] == "ok" and bm["harness_tools"]["estado"] == "ok"
    assert all(o.get("think_level") == "low" for _, o in mundo.peticiones)            # razonamiento APAGADO en Rápido
    assert res["modelos"]["a:8b"]["clase"]["clase"] == "adaptado" and res["modelos"]["a:8b"]["clase_aplicada"]
    assert json.loads(mundo.perfiles.read_text())["a:8b"]["harness"]["clase"]["clase"] == "adaptado"
    js, md = E.escribir_informe(res, salida)
    d = json.loads(js.read_text())
    assert d["marcador"]["modelos"]["a:8b"]["publica"]["gsm8k"]["n"] == 3 and d["marcador"]["modelos"]["a:8b"]["rendimiento"]["generacion_tok_s"]
    txt = md.read_text()
    assert "## Marcador" in txt and "### Escala pública" in txt and "### Andromeda" in txt and "IC 95 %" in txt and "adaptado" in txt


def test_bfcl_por_categorias_y_tope_de_tiempo(tmp_path, datos):
    R.cargar_todo()
    ctx = RU.Ctx(modelo="m", chat=chat_oraculo(), n=None, base_datos=datos, opciones={"categorias": ["simple"]})
    assert _run(RU.run_bfcl(R.REGISTRO["bfcl"], ctx))["n_items"] == 1

    async def lento(msgs, opts):
        await asyncio.sleep(0.08)
        return rep("Answer: 12")
    ctx = RU.Ctx(modelo="m", chat=lento, n=None, base_datos=datos, opciones={"tope_s": 0.05})
    r = _run(RU.run_gsm8k(R.REGISTRO["gsm8k"], ctx))
    assert r["omitidos_por_tope"] == 2 and r["n_items"] == 1 and any("Presupuesto de tiempo" in a for a in r["avisos"])


# ── reanudación, partes y caché ────────────────────────────────────────────────────────────────────────────────────────
def test_reanudar_tras_un_corte_y_por_partes(tmp_path, datos):
    salida = tmp_path / "evaluacion-rapido-x.json"
    mundo = Mundo(tmp_path, harness_falla={"b:8b"})
    with pytest.raises(RuntimeError):
        _evaluar(mundo, ["a:8b", "b:8b"], "rapido", datos, salida)
    assert json.loads(salida.read_text())["modelos"]["a:8b"]["estado"] == "medido"
    mundo2 = Mundo(tmp_path)
    res = _evaluar(mundo2, ["a:8b", "b:8b"], "rapido", datos, salida)
    assert not [p for p in mundo2.peticiones if p[0] == "a:8b"]                  # lo ya medido no se repite
    assert not [e for e in mundo2.eventos if e[0] == "harness" and e[1] == "a:8b"]
    assert res["modelos"]["b:8b"]["estado"] == "medido" and res["modelos"]["b:8b"]["benchmarks"]["gsm8k"]["estado"] == "ok"
    # por partes: primero solo el banco, luego solo la escala pública
    s2 = tmp_path / "evaluacion-rapido-partes.json"
    m3 = Mundo(tmp_path)
    r1 = _evaluar(m3, ["c:8b"], "rapido", datos, s2, partes={"harness"})
    assert not m3.peticiones and not r1["modelos"]["c:8b"]["benchmarks"]
    r2 = _evaluar(Mundo(tmp_path), ["c:8b"], "rapido", datos, s2, partes={"publica"})
    assert "gsm8k" in r2["modelos"]["c:8b"]["benchmarks"] and "skills" not in r2["modelos"]["c:8b"]["benchmarks"]
    assert r2["modelos"]["c:8b"]["partes"] == {"harness": "hecho", "publica": "hecho"}
    # otro plan sobre el mismo fichero se niega
    with pytest.raises(ValueError):
        _run(E.evaluar(["c:8b"], E.plan_modo("completo"), Mundo(tmp_path).deps(), salida=s2, base_datos=datos, directorio=tmp_path))


def test_cache_por_digest_no_vuelve_a_cargar_el_modelo(tmp_path, datos):
    cache = tmp_path / "cache"
    _evaluar(Mundo(tmp_path), ["a:8b"], "rapido", datos, tmp_path / "evaluacion-rapido-1.json", cache_dir=cache)
    m2 = Mundo(tmp_path)
    r = _evaluar(m2, ["a:8b"], "rapido", datos, tmp_path / "evaluacion-rapido-2.json", cache_dir=cache)
    assert r["modelos"]["a:8b"]["de_cache"] and not m2.peticiones and not [e for e in m2.eventos if e[0] in ("harness", "lease")]
    assert r["modelos"]["a:8b"]["benchmarks"]["gsm8k"]["estado"] == "ok"
    m3 = Mundo(tmp_path, digest={"a:8b": "sha-nuevo"})
    _evaluar(m3, ["a:8b"], "rapido", datos, tmp_path / "evaluacion-rapido-3.json", cache_dir=cache)
    assert m3.peticiones                                                             # nuevo pull: se mide otra vez
    m4 = Mundo(tmp_path)
    _evaluar(m4, ["a:8b"], "rapido", datos, tmp_path / "evaluacion-rapido-4.json", cache_dir=cache, forzar=True)
    assert m4.peticiones


# ── simulador de usuario de τ²-bench ───────────────────────────────────────────────────────────────────────────────────
def _perfiles_con_clases(p: Path):
    from app.core import model_class as mc
    for m, tools, clase in (("grande:30b", [58, 61], "adaptado"), ("medio:12b", [50, 61], "adaptado"), ("chico:3b", [1, 61], "solo_chat")):
        mc.registrar(p, m, {"clase": clase, "fecha": "2026-11-25T09:00:00", "origen": "banco:rapido", "harness_version": mc.HARNESS_VERSION,
                            "medidas": {"native": {"tools": tools, "code": [5, 6]}}, "modo": "native", "perfil": "rapido"})


def test_simulador_tau2_fijo_siguiente_y_ausente(tmp_path):
    p = tmp_path / "model_profiles.json"
    _perfiles_con_clases(p)
    from app.core import model_class as mc
    inst = [{"name": n, "size": s} for n, s in (("grande:30b", 18e9), ("medio:12b", 8e9), ("chico:3b", 2e9), ("nomic-embed-text", 1e8))]
    rk = E.ranking_simulador(inst, mc._load(p), directorio=tmp_path)
    assert [r["modelo"] for r in rk] == ["grande:30b", "medio:12b"]
    assert E.elegir_simulador("x:8b", rk)["modelo"] == "grande:30b"
    s = E.elegir_simulador("grande:30b", rk)
    assert s["modelo"] == "medio:12b" and "siguiente" in s["motivo"]
    assert E.elegir_simulador("x:8b", rk, "otro:7b") == {"modelo": "otro:7b", "motivo": "configurado (--usuario-tau2 / ANDROMEDA_TAU2_USUARIO)"}
    assert E.elegir_simulador("grande:30b", rk, "grande:30b")["modelo"] == "medio:12b"
    n = E.elegir_simulador("x:8b", [])
    assert n["modelo"] is None and "no se usa el propio modelo" in n["motivo"]
    # el marcador más reciente manda sobre el tamaño
    (tmp_path / "scorecard-20261125.json").write_text(json.dumps({"modelos": {"medio:12b": {"indice": {"valor": 0.8}},
                                                                               "grande:30b": {"indice": {"valor": 0.6}}}}))
    assert E.ranking_simulador(inst, mc._load(p), directorio=tmp_path)[0]["modelo"] == "medio:12b"


def test_tau2_en_completo_registra_simulador_o_queda_no_disponible(tmp_path, datos):
    mundo = Mundo(tmp_path, caps={"x:8b": ["completion", "tools"]})
    res = _evaluar(mundo, ["x:8b"], "completo", datos, tmp_path / "evaluacion-completo-a.json")
    b = res["modelos"]["x:8b"]
    assert b["tau2_simulador"]["modelo"] is None and b["benchmarks"]["tau2"]["estado"] == "no_disponible"
    assert "propio modelo" in b["benchmarks"]["tau2"]["motivo"]
    _perfiles_con_clases(mundo.perfiles)
    res = _evaluar(Mundo(tmp_path, caps={"x:8b": ["completion", "tools"]}), ["x:8b"], "completo", datos,
                   tmp_path / "evaluacion-completo-b.json", instalados=[{"name": "medio:12b", "size": 8e9}, {"name": "x:8b"}])
    b = res["modelos"]["x:8b"]
    assert b["tau2_simulador"]["modelo"] == "medio:12b" and res["tau2_simulador"]["ranking"][0] == "medio:12b"
    assert "tau2" in b["benchmarks"]              # el harness oficial no está instalado aquí: «no disponible» con lo que falta
    assert b["benchmarks"]["tau2"]["estado"] == "no_disponible" and "tau2" in b["benchmarks"]["tau2"]["motivo"]


# ── razonamiento con y sin ─────────────────────────────────────────────────────────────────────────────────────────────
def _r(oks, seg, gen=None, energia=None):
    r = {"estado": "ok", "n_items": len(oks), "segundos": seg, "items": [{"id": str(i), "ok": o} for i, o in enumerate(oks)],
         "inferencia": {"generacion_tokens": gen} if gen else {}}
    if energia:
        r["recursos"] = {"energia_j": energia}
    return r


def test_comparar_think_ganancia_coste_y_decision():
    sin = {"gsm8k": _r([True] * 15 + [False] * 15, 30, 3000, 300), "ifeval": _r([True] * 20 + [False] * 10, 30),
           "gpqa_diamond": _r([True] * 5, 5), "math500": _r([True] * 10 + [False] * 20, 30)}
    con = {"gsm8k": _r([True] * 27 + [False] * 3, 60, 12000, 900), "ifeval": _r([True] * 20 + [False] * 10, 90),
           "gpqa_diamond": _r([True] * 5, 25), "math500": _r([True] * 15 + [False] * 15, 300)}
    a = E.comparar_think(sin, con)
    g = a["por_benchmark"]["gsm8k"]
    assert g["ganancia_puntos"] == 40.0 and g["coste_tiempo_x"] == 2.0 and g["coste_energia_x"] == 3.0 and g["gen_item_con"] == 400.0
    t = a["por_tarea"]
    assert t["matematicas"]["decision"] == "activar"                 # +28 puntos de media en mates, aunque MATH-500 cueste 10×
    assert t["instrucciones"]["decision"] == "apagar" and "no compensa" in t["instrucciones"]["motivo"]
    assert t["conocimiento"]["decision"] == "sin_evidencia"
    assert E.decidir_think(50, 6.0, 9.0)["decision"] == "apagar" and E.decidir_think(50, 20.0, 9.0)["decision"] == "activar"
    hs = [{"modelo": "m", "suite": "code", "tarea": f"c{i}", "tool_mode": "native", "rep": 0, "exito": i < 2, "segundos": 10}
          for i in range(25)]
    hc = [{**u, "exito": True, "segundos": 20} for u in hs]
    a = E.comparar_think({}, {}, harness_sin=hs, harness_con=hc, modelo="m")
    assert a["por_benchmark"]["harness_code"]["ganancia_puntos"] == 92.0 and a["por_tarea"]["codigo"]["decision"] == "activar"


def test_completo_mide_con_y_sin_razonamiento_solo_si_el_modelo_piensa(tmp_path, datos, monkeypatch):
    monkeypatch.setitem(E.THINK_REGLA, "min_n", 1)
    caps = {"piensa:8b": ["completion", "tools", "thinking"], "plano:8b": ["completion", "tools"]}
    mundo = Mundo(tmp_path, caps=caps)
    salida = tmp_path / "evaluacion-completo-t.json"
    res = _evaluar(mundo, ["piensa:8b", "plano:8b"], "completo", datos, salida)
    th = res["modelos"]["piensa:8b"]["think"]
    assert th["medido"] and th["por_benchmark"]["gsm8k"]["ganancia_puntos"] > 0
    assert th["por_tarea"]["matematicas"]["decision"] == "activar" and th["por_tarea"]["codigo"]["decision"] == "activar"
    assert th["por_tarea"]["instrucciones"]["decision"] == "apagar"
    assert ("harness", "piensa:8b", "rapido", True) in mundo.eventos and ("harness", "plano:8b", "rapido", True) not in mundo.eventos
    altos = {m for m, o in mundo.peticiones if o.get("think_level") == "high"}
    assert altos == {"piensa:8b"} and res["modelos"]["plano:8b"]["think"]["medido"] is False
    # la pasada principal va SIEMPRE sin razonamiento; el subconjunto con razonamiento, en su propio fichero
    assert res["modelos"]["piensa:8b"]["benchmarks"]["gsm8k"]["puntuacion"] < th["por_benchmark"]["gsm8k"]["puntos_con"] / 100 + 1e-9
    assert (tmp_path / "evaluacion-completo-t-think.json").exists()
    js, md = E.escribir_informe(res, salida)
    assert "### Razonamiento · piensa:8b" in md.read_text() and "--aplicar-think" in md.read_text()


def test_aplicar_think_al_perfil_y_la_app_lo_usa(tmp_path, monkeypatch):
    from app.core import model_class as mc
    from app.core import reasoning
    from app.inference.backend import OllamaBackend
    p = tmp_path / "model_profiles.json"
    monkeypatch.setattr(mc, "_store_path", lambda: p)
    monkeypatch.delenv("ANDROMEDA_AGENT_THINK_LEVEL", raising=False)
    reasoning.register_thinking("piensa:8b", True)
    an = {"por_tarea": {"herramientas": {"decision": "activar", "motivo": "+12", "n": 40, "ganancia_puntos": 12.0, "coste_tiempo_x": 2.0},
                        "instrucciones": {"decision": "apagar", "motivo": "no compensa", "n": 40}}}
    reg = E.aplicar_think(p, "piensa:8b", an, digest="sha-1")
    assert reg["revisable"] and reg["digest"] == "sha-1"
    assert mc.think_nivel("piensa:8b", "herramientas") == "high" and mc.think_nivel("piensa:8b", "instrucciones") == "low"
    assert mc.think_nivel("piensa:8b", "matematicas") is None and mc.think_nivel("otro:8b", "herramientas") is None
    be = OllamaBackend("http://127.0.0.1:9", "piensa:8b")
    assert be.build_chat_body([{"role": "user", "content": "hola"}], {"tools": []})["think"] is True
    assert be.build_chat_body([{"role": "user", "content": "hola"}], {"think_task": "instrucciones"})["think"] is False
    assert be.build_chat_body([{"role": "user", "content": "hola"}], {"think_level": "low"})["think"] is False   # la petición manda
    monkeypatch.setenv("ANDROMEDA_AGENT_THINK_LEVEL", "low")
    assert be.build_chat_body([{"role": "user", "content": "hola"}], {"tools": []})["think"] is False          # y el entorno también
    # sin recomendación aplicada: lo de siempre (apagado)
    p.write_text("{}")
    monkeypatch.delenv("ANDROMEDA_AGENT_THINK_LEVEL")
    assert be.build_chat_body([{"role": "user", "content": "hola"}], {"tools": []})["think"] is False


# ── estimador ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_estimador_telemetria_tamano_y_tabla(tmp_path):
    rap, comp = E.plan_modo("rapido"), E.plan_modo("completo")
    e12 = E.estimar_modelo(rap, "h:12b", ficha={"parametros": "12B"}, directorio=tmp_path, concurrencia=4)
    e40 = E.estimar_modelo(rap, "h:40b", ficha={"parametros": "40B"}, directorio=tmp_path, concurrencia=4)
    assert 10 <= e12["minutos"] <= 40 and e40["minutos"] > 2 * e12["minutos"] and "tamaño" in e12["fuente"]
    assert E.estimar_modelo(comp, "h:12b", ficha={"parametros": "12B"}, directorio=tmp_path)["minutos"] > 10 * e12["minutos"]
    piensa = E.estimar_modelo(comp, "h:12b", ficha={"parametros": "12B"}, directorio=tmp_path, piensa=True)
    assert piensa["segundos"]["think"] > 0
    # telemetría guardada: segundos por ítem reales y tok/s reales mandan sobre la hipótesis
    (tmp_path / "escala-20261120.json").write_text(json.dumps({"modelos": {"t:8b": {"benchmarks": {"ifeval": {
        "estado": "ok", "n_items": 10, "segundos": 30.0, "inferencia": {"generacion_tokens": 6400, "generacion_s": 100.0}}}}}}))
    (tmp_path / "harness-multi-20261120.json").write_text(json.dumps({"unidades": [
        {"modelo": "t:8b", "suite": "code", "segundos": 20.0}, {"modelo": "t:8b", "suite": "code", "segundos": 40.0}]}))
    tel = E.telemetria("t:8b", tmp_path)
    assert tel["seg_item"]["ifeval"] == 3.0 and tel["seg_unidad"]["code"] == 30.0 and tel["gen_tok_s"] == 64.0
    et = E.estimar_modelo(rap, "t:8b", ficha={"parametros": "8B"}, directorio=tmp_path, concurrencia=4)
    assert "telemetría" in et["fuente"] and et["factor"] == 0.5
    tabla, d = E.tabla_estimacion(["t:8b", "h:40b"], fichas={"h:40b": {"parametros": "40B"}}, directorio=tmp_path, concurrencia=4)
    assert "| modelo | fuente | Rápido | Completo |" in tabla and "t:8b" in tabla and "h:40b" in tabla and "total" in tabla
    assert set(d["t:8b"]) == {"rapido", "completo"}


def test_cli_estimar_integro_y_ci_de_punta_a_punta(tmp_path, capsys):
    assert E.main(["--modo", "rapido", "--modelos", "a:8b,b:30b", "--estimar", "--ci"]) == 0
    out = capsys.readouterr().out
    assert "Rápido" in out and "Completo" in out and "a:8b" in out and "b:30b" in out
    assert E.main(["--modo", "integro", "--modelos", "a:8b", "--ci", "--salida", str(tmp_path / "i.json")]) == 2
    assert "DÍAS" in capsys.readouterr().out and not (tmp_path / "i.json").exists()
    salida = tmp_path / "evaluacion-rapido-sim.json"
    assert E.main(["--modo", "rapido", "--modelos", "sim:1b", "--ci", "--salida", str(salida), "--partes", "harness,andromeda"]) == 0
    d = json.loads(salida.read_text())
    assert d["proveedor"] == "simulado" and d["modelos"]["sim:1b"]["estado"] == "medido" and "marcador" in d
    assert not d["modelos"]["sim:1b"].get("clase_aplicada")                      # simulado: nunca toca las fichas
    assert "SIMULADO" in salida.with_suffix(".md").read_text()


def test_script_de_mac_dos_modos_y_banco_avanzado():
    s = (RAIZ / "scripts" / "mac" / "evaluar-modelos.command").read_text(encoding="utf-8")
    for x in ("eval.evaluar", "--estimar", "Enter = Rápido", "caffeinate", "ulimit -n", "powermetrics", "Dile a Claude: ya está",
              "--modo", "rapido", "completo", "--monitor"):
        assert x in s, x
    assert "|| " + "true" not in s and "estandar" not in s and "integro" not in s     # solo Rápido / Completo en el doble clic
    import os
    assert os.access(RAIZ / "scripts" / "mac" / "evaluar-modelos.command", os.X_OK)
    assert "avanzado" in (RAIZ / "scripts" / "mac" / "banco-modelos.command").read_text(encoding="utf-8").lower()


def test_ollama_falso_por_http_con_las_dependencias_reales_un_solo_llm(tmp_path, datos, monkeypatch):
    """Cableado REAL (OllamaBackend, harness_multi.ejecutar, single_model.shared_model) contra el Ollama falso por HTTP del lote
    BANCO-RAPIDO: nunca dos modelos cargados ni en vuelo, concurrencia dentro del mismo modelo y clase escrita en la ficha."""
    from test_lote_banco_rapido import Fake
    monkeypatch.setenv("ANDROMEDA_SINGLE_MODEL", "1")
    monkeypatch.delenv("ANDROMEDA_AGENT_THINK_LEVEL", raising=False)
    fake = Fake(retardo=0.01)
    try:
        deps = E.deps_ollama(fake.url, num_ctx=4096, perfiles=tmp_path / "model_profiles.json", log=lambda *_: None,
                             cache_harness=tmp_path / "cache", concurrencia=3)
        plan = E.plan_modo("rapido")
        plan["harness"]["suites"] = ["code", "tools"]           # HAR-05 necesita el backend completo: fuera de esta prueba
        res = _run(E.evaluar(["bueno:1b", "mudo:1b"], plan, deps, salida=tmp_path / "evaluacion-rapido-http.json", base_datos=datos,
                             directorio=tmp_path, partes={"harness", "publica", "andromeda"}))
    finally:
        fake.cerrar()
    assert fake.max_cargados == 1 and fake.max_modelos_en_vuelo == 1 and fake.max_en_vuelo >= 2
    assert res["modelos"]["bueno:1b"]["clase"]["clase"] == "adaptado" and res["modelos"]["mudo:1b"]["clase"]["clase"] == "solo_chat"
    d = json.loads((tmp_path / "model_profiles.json").read_text())
    assert d["bueno:1b"]["harness"]["clase"]["clase"] == "adaptado"
    bm = res["modelos"]["bueno:1b"]["benchmarks"]
    assert bm["gsm8k"]["estado"] == "ok" and bm["gsm8k"]["inferencia"]["llamadas_modelo"] == 3 and bm["harness_tools"]["estado"] == "ok"
    assert (tmp_path / "harness-multi-rapido-http.json").exists()
