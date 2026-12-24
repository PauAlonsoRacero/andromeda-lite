"""P6b: banco multimodelo del harness (eval/harness_multi.py) contra un Ollama FALSO local (127.0.0.1, sin modelos reales ni red).

El Ollama falso simula tres «modelos» con comportamientos distintos:
  · bueno:1b     hace bien las tareas (repite el guion `oraculo` del banco de Code y la respuesta esperada de tool_calling.jsonl);
  · jsonroto:1b  en modo structured devuelve SIEMPRE JSON cortado; en native lo corta en uno de cada tres casos de herramientas;
  · editmal:1b   como bueno, pero cada `edit_file` busca un texto que no existe.
Comprueba la clasificación de errores, el agregado, el control de un solo LLM, la reanudación, que la propuesta solo sale con
evidencia y que --apply-proposal no toca nada sin confirmación y es reversible."""
import asyncio
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / "backend"))

from eval import code_bench as cb  # noqa: E402
from eval import harness_multi as hm  # noqa: E402
from eval import tool_calling_eval as tce  # noqa: E402

MODELOS = ["bueno:1b", "jsonroto:1b", "editmal:1b"]
TAREAS = {t["prompt"]: t for t in cb.cargar_tareas()[0]}
CASOS = {c["prompt"]: c for c in tce.load()}
INDICE = {c["id"]: i for i, c in enumerate(tce.load())}


class FakeOllama:
    def __init__(self):
        self.cargados: set = set()
        self.max_cargados = 0
        self.descargas: list = []
        self.peticiones: list = []
        self.uso_extra: dict = {}                  # TELEMETRÍA: *_duration que añade el Ollama falso (vacío = como antes)
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, obj, code=200, ndjson=False):
                b = (json.dumps(obj) + "\n").encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/x-ndjson" if ndjson else "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                if self.path.startswith("/api/tags"):
                    return self._send({"models": [{"name": m, "model": m, "size": 10**9} for m in MODELOS]})
                if self.path.startswith("/api/ps"):
                    return self._send({"models": [{"name": m, "model": m, "size": 10**9} for m in sorted(fake.cargados)]})
                if self.path.startswith("/api/version"):
                    return self._send({"version": "0.0-falso"})
                return self._send({})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.path.startswith("/api/generate"):
                    if body.get("keep_alive") in (0, "0"):
                        fake.cargados.discard(body.get("model"))
                        fake.descargas.append(body.get("model"))
                    return self._send({"done": True})
                if self.path.startswith("/api/show"):
                    return self._send({"capabilities": ["completion", "tools"], "model_info": {}})
                if self.path.startswith("/api/chat"):
                    fake.cargados.add(body["model"])
                    fake.max_cargados = max(fake.max_cargados, len(fake.cargados))
                    fake.peticiones.append({"model": body["model"], "options": body.get("options") or {}})
                    msg = fake.responder(body)
                    out = {"message": {"role": "assistant", **msg}, "done": True, "prompt_eval_count": 50, "eval_count": 10, **fake.uso_extra}
                    return self._send(out, ndjson=bool(body.get("stream")))
                return self._send({}, 404)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    # ── comportamiento por modelo ──
    def responder(self, body: dict) -> dict:
        modelo, msgs = body["model"], body["messages"]
        estructurado = "format" in body and body["format"] is not None
        usuario = [m["content"] for m in msgs if m.get("role") == "user"]
        tarea = next((TAREAS[u] for u in usuario if u in TAREAS), None)
        caso = CASOS.get(usuario[-1]) if usuario else None
        if tarea is not None:
            ronda = sum(1 for m in msgs if m.get("role") == "assistant")
            llamadas = [dict(c, arguments=dict(c["arguments"])) for c in tarea["oraculo"][ronda]] if ronda < len(tarea["oraculo"]) else []
            if modelo == "editmal:1b":
                for c in llamadas:
                    if c["name"] == "edit_file":
                        c["arguments"]["find"] = "TEXTO_QUE_NO_EXISTE_EN_EL_ARCHIVO"
            roto = modelo == "jsonroto:1b" and estructurado
        elif caso is not None:
            e = caso["esperado"]
            args = [] if e["tool"] is None else (e["args"] if isinstance(e["args"], list) else [e["args"]])
            llamadas = [{"name": e["tool"], "arguments": a} for a in args]
            roto = modelo == "jsonroto:1b" and (estructurado or INDICE[caso["id"]] % 3 == 0)
        else:
            llamadas, roto = [], False
        if roto:
            return {"content": '{"message": "", "tool_calls": [{"name": "write_file", "arguments": {"path": "a.txt", "content": "sin cerrar'}
        if estructurado:
            return {"content": json.dumps({"message": "" if llamadas else "Hecho.", "tool_calls": llamadas})}
        if llamadas:
            return {"content": "", "tool_calls": [{"function": c} for c in llamadas]}
        return {"content": "Hecho." if tarea else "Respuesta sin herramientas."}

    def cerrar(self):
        self.srv.shutdown()


@pytest.fixture()
def fake(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SINGLE_MODEL", "1")      # conftest lo apaga; aquí se prueba que el banco lo respeta
    f = FakeOllama()
    yield f
    f.cerrar()


def _correr(fake, tmp_path, **kw):
    params = dict(modelos=MODELOS, suites=["code", "tools"], reps=1, tool_modes=["native", "structured"], temperaturas=[None],
                  salida=tmp_path / "r.json", proveedor="ollama", base=fake.url, log=lambda *_: None)
    params.update(kw)
    return asyncio.run(hm.ejecutar(**params))


# ── clasificación ────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_p6b_clasifica_errores_con_los_mensajes_reales_de_las_herramientas():
    from app.agent.edit_apply import EditError, apply_edit
    from app.agent.patch_apply import PatchError, apply_patch
    with pytest.raises(EditError) as no_hay:
        apply_edit("a = 1\n", "b = 2", "c = 3")
    with pytest.raises(EditError) as varias:
        apply_edit("x = 1\nx = 1\n", "x = 1", "x = 2")
    with pytest.raises(PatchError) as parche:
        apply_patch("a\n", "", "f.py")
    assert hm.clasificar_herramienta("edit_file", str(no_hay.value)) == "edit_sin_coincidencia"
    assert hm.clasificar_herramienta("edit_file", str(varias.value)) == "edit_ambiguo"
    assert hm.clasificar_herramienta("apply_patch", str(parche.value)) == "apply_patch_fallido"
    assert hm.clasificar_herramienta("foo", "herramienta desconocida: foo") == "herramienta_inexistente"
    assert hm.clasificar_herramienta("write_file", "falta el argumento obligatorio «path». Ejemplo válido: {}") == "argumentos_invalidos"
    assert hm.clasificar_herramienta("write_file", "denegado: el usuario rechazó la acción") is None      # no es un error del modelo
    assert hm._contenido_json_roto('{"message": "", "tool_calls": [{"name": "x", "arguments": {"a": "b', "structured")
    assert hm._contenido_json_roto('{"name": "get_weather", "arguments": {"city": "Mad', "native")
    assert not hm._contenido_json_roto("Hace sol en Madrid.", "native")
    assert not hm._contenido_json_roto('{"message": "hola", "tool_calls": []}', "structured")


# ── ejecución contra el Ollama falso ─────────────────────────────────────────────────────────────────────────────────────
def test_p6b_tres_modelos_agregado_clasificacion_y_un_solo_llm(fake, tmp_path):
    res = _correr(fake, tmp_path)
    assert res["completo"] and res["proveedor"] == "ollama"
    c = res["comparabilidad"]
    assert set(c["tareas_sha"]) == {"code", "tools"} and c["commit"] and c["hardware"].get("hw_id") and c["ollama_version"] == "0.0-falso"
    n = len(cb.cargar_tareas()[0]) + len(tce.load())
    assert len(res["unidades"]) == 3 * 2 * n
    assert len({hm.clave(u) for u in res["unidades"]}) == len(res["unidades"])
    # Lite: un solo LLM a la vez; al pasar al siguiente modelo se descargó el anterior
    assert fake.max_cargados == 1
    assert {"bueno:1b", "jsonroto:1b"} <= set(fake.descargas)
    assert [m for m in res["modelos"] if res["modelos"][m]["estado"] == "medido"] == MODELOS
    r = res["resumen"]
    bueno, jr, em = r["bueno:1b"], r["jsonroto:1b"], r["editmal:1b"]
    assert bueno["native@T=perfil"]["global"]["exito"] == 1.0 and bueno["structured@T=perfil"]["global"]["exito"] == 1.0
    assert bueno["native@T=perfil"]["code"]["errores"] == {"edit_ambiguo": 1}      # el guion de corregir_suma lo trae a propósito
    # jsonroto: structured siempre roto → nada sale; native rompe 1 de cada 3 casos de herramientas
    s = jr["structured@T=perfil"]["global"]
    assert s["unidades_con"]["json_roto"] == s["n"] and jr["structured@T=perfil"]["code"]["exito"] == 0.0
    sin_tool = sum(1 for c in tce.load() if c["esperado"]["tool"] is None)
    assert jr["structured@T=perfil"]["tools"]["exito"] == round(sin_tool / len(tce.load()), 3)    # solo aciertan los «no llames»
    nt = jr["native@T=perfil"]["tools"]
    assert nt["unidades_con"]["json_roto"] == len([i for i in INDICE.values() if i % 3 == 0])
    assert jr["native@T=perfil"]["code"]["exito"] == 1.0
    # editmal: edit_file sin coincidencia; apply_patch sigue bien
    ec = em["native@T=perfil"]["code"]
    assert ec["errores"].get("edit_sin_coincidencia", 0) >= 3 and "apply_patch_fallido" not in ec["errores"]
    assert ec["por_tarea"]["code:corregir_off_by_one"] == "1/1" and ec["por_tarea"]["code:pagina_estilos"] == "0/1"
    assert em["native@T=perfil"]["tools"]["exito"] == 1.0
    for cfgs in r.values():
        for d in cfgs.values():
            g = d["global"]
            assert g["latencia_p50_s"] is not None and g["latencia_p95_s"] >= g["latencia_p50_s"]
            assert g["tokens_entrada"] > 0 and g["tokens_fuente"] == "proveedor"
    # el JSON en disco es el mismo resultado y el informe Markdown se genera
    disco = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    assert len(disco["unidades"]) == len(res["unidades"])
    md = hm.informe_md(res)
    assert "jsonroto:1b" in md and "json_roto" in md and "edit_sin_coincidencia" in md

    # ── propuesta: solo con evidencia ──
    prop = hm.proponer(res, {"min_llamadas_patch": 2})
    aj = {m: {a["ajuste"]: a for a in d["ajustes"]} for m, d in prop["modelos"].items()}
    assert aj["jsonroto:1b"]["tool_mode"]["estado"] == "propuesto" and aj["jsonroto:1b"]["tool_mode"]["valor"] == "native"
    assert aj["jsonroto:1b"]["tool_mode"]["n"] == {"native": n, "structured": n}
    assert aj["jsonroto:1b"]["recordatorio_formato"]["estado"] == "propuesto"
    assert aj["editmal:1b"]["herramienta_edicion"]["estado"] == "propuesto" and aj["editmal:1b"]["herramienta_edicion"]["valor"] == "apply_patch"
    assert not any(a["estado"] == "propuesto" for a in aj["bueno:1b"].values())
    for m in MODELOS:                                  # 6 tareas de Code < 10 y una sola temperatura: sin evidencia
        assert aj[m]["max_rondas"]["estado"] == "sin_evidencia"
        assert aj[m]["temperatura"]["estado"] == "sin_evidencia"
        for a in aj[m].values():
            assert a["metrica"] and "n" in a
    # con los umbrales por defecto, 1 llamada a apply_patch por modo no basta para comparar herramientas de edición
    assert {a["ajuste"]: a for a in hm.proponer(res)["modelos"]["editmal:1b"]["ajustes"]}["herramienta_edicion"]["estado"] == "sin_evidencia"


def test_p6b_muestra_pequena_no_propone_nada(fake, tmp_path):
    solo = {"corregir_suma", "pagina_estilos", "simple-tiempo-0", "simple-tiempo-1", "no_call-0"}
    res = _correr(fake, tmp_path, solo=solo)
    assert len(res["unidades"]) == 3 * 2 * len(solo)
    prop = hm.proponer(res)
    for m, d in prop["modelos"].items():
        for a in d["ajustes"]:
            assert a["estado"] == "sin_evidencia", (m, a)
    # y una propuesta sin ajustes «propuesto» no aplica nada aunque se confirme
    p = tmp_path / "prop.json"
    p.write_text(json.dumps(prop), encoding="utf-8")
    assert hm.aplicar_propuesta(p, tmp_path / "perfiles.json", confirmar=lambda _: "aplicar", log=lambda *_: None) is None
    assert not (tmp_path / "perfiles.json").exists()


def test_p6b_temperatura_llega_a_ollama(fake, tmp_path):
    _correr(fake, tmp_path, modelos=["bueno:1b"], suites=["tools"], tool_modes=["native"], temperaturas=[0.2], solo={"simple-tiempo-0"})
    assert fake.peticiones and all(p["options"].get("temperature") == 0.2 for p in fake.peticiones)


def test_p6b_modelo_no_instalado_se_anota_y_no_se_mide(fake, tmp_path):
    res = _correr(fake, tmp_path, modelos=["bueno:1b", "noexiste:9b"], suites=["tools"], solo={"simple-tiempo-0"})
    assert res["modelos"]["noexiste:9b"]["estado"] == "no_instalado"
    assert {u["modelo"] for u in res["unidades"]} == {"bueno:1b"} and res["completo"]


# ── reanudación ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_p6b_reanuda_sin_repetir_lo_medido(fake, tmp_path):
    solo = {"corregir_suma", "simple-tiempo-0", "simple-tiempo-1", "no_call-0"}
    vistas: list = []

    class Corte(Exception):
        pass

    def cortar(u):
        vistas.append(hm.clave(u))
        if len(vistas) == 5:
            raise Corte()
    with pytest.raises(Corte):
        _correr(fake, tmp_path, solo=solo, on_unidad=cortar)
    parcial = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    assert len(parcial["unidades"]) == 5 and parcial["completo"] is False
    segunda: list = []
    res = _correr(fake, tmp_path, solo=solo, on_unidad=lambda u: segunda.append(hm.clave(u)))
    total = 3 * 2 * len(solo)
    assert len(segunda) == total - 5 and not set(segunda) & set(vistas[:5])
    assert len(res["unidades"]) == total and res["completo"]
    # tercera vez: nada que medir
    tercera: list = []
    _correr(fake, tmp_path, solo=solo, on_unidad=lambda u: tercera.append(u))
    assert tercera == []
    # un resultado de otro banco (tareas cambiadas) no se mezcla: se niega a reanudar
    d = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    d["comparabilidad"]["tareas_sha"]["code"] = "otra-version"
    (tmp_path / "r.json").write_text(json.dumps(d), encoding="utf-8")
    with pytest.raises(hm.NoReanudable):
        _correr(fake, tmp_path, solo=solo)
    res = _correr(fake, tmp_path, solo={"simple-tiempo-0"}, nuevo=True)
    assert len(res["unidades"]) == 3 * 2


# ── HAR-05 ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_p6b_har05_se_convierte_en_filas_por_escenario(fake, tmp_path):
    llamadas = []

    def runner(modelo, temp, solo):
        llamadas.append((modelo, tuple(solo)))
        return {"scenarios": [
            {"id": "a", "ok": True, "turns": [{"seconds": 1.0, "rounds": 2, "tool_calls": 1, "tools": ["write_file"], "tokens_in": 10, "tokens_out": 5, "stop": "done"}]},
            {"id": "b", "ok": False, "turns": [{"seconds": 3.0, "rounds": 25, "tool_calls": 2, "tools": ["edit_file", "foo"], "stop": "rounds",
                                                "fallos": ["no existe x"], "fallos_herramienta": ["edit_file: no se encontró el texto a reemplazar",
                                                                                                 "foo: herramienta desconocida: foo"]}]}]}
    import eval.harness_multi as mod
    orig = mod._har05_mod

    class H5:
        ESCENARIOS = tmp_path / "esc.json"
        ACEPTACION = tmp_path / "acc.json"

        @staticmethod
        def config_sha(e, a):
            return "sha-h5"
    H5.ESCENARIOS.write_text(json.dumps({"escenarios": [{"id": "a"}, {"id": "b"}]}), encoding="utf-8")
    H5.ACEPTACION.write_text("{}", encoding="utf-8")
    mod._har05_mod = lambda: H5
    try:
        res = _correr(fake, tmp_path, modelos=["bueno:1b"], suites=["har05"], har05_runner=runner)
    finally:
        mod._har05_mod = orig
    assert llamadas == [("bueno:1b", ("a", "b"))]                # una vez por modelo (no por tool_mode)
    filas = {u["tarea"]: u for u in res["unidades"]}
    assert filas["a"]["exito"] and filas["a"]["tool_mode"] == "auto" and filas["a"]["tokens_entrada"] == 10
    assert filas["b"]["errores"] == {"edit_sin_coincidencia": 1, "herramienta_inexistente": 1, "bucle_rondas": 1}
    assert res["comparabilidad"]["tareas_sha"] == {"har05": "sha-h5"}


# ── aplicar / revertir ───────────────────────────────────────────────────────────────────────────────────────────────────
def _propuesta(tmp_path) -> Path:
    prop = {"proveedor": "ollama", "modelos": {
        "jsonroto:1b": {"ajustes": [
            {"ajuste": "tool_mode", "estado": "propuesto", "valor": "native", "metrica": "éxito por modo", "valores": {"native": 0.9, "structured": 0.0},
             "n": {"native": 67, "structured": 67}, "motivo": "native supera a structured en 90%"},
            {"ajuste": "temperatura", "estado": "sin_evidencia", "valor": None, "metrica": "x", "valores": {}, "n": 0, "motivo": "poca muestra"}]},
        "nuevo:1b": {"ajustes": [
            {"ajuste": "recordatorio_formato", "estado": "propuesto", "valor": True, "metrica": "JSON roto", "valores": {"tasa": 0.3}, "n": 67, "motivo": "30%"}]}}}
    p = tmp_path / "harness-perfiles-propuestos-x.json"
    p.write_text(json.dumps(prop), encoding="utf-8")
    return p


def test_p6b_apply_proposal_sin_confirmacion_no_toca_nada(tmp_path):
    perf = tmp_path / "model_profiles.json"
    original = json.dumps({"jsonroto:1b": {"probe_version": 2, "recommended_mode": "structured", "reason": "sonda", "tools_rating": "fiable"}})
    perf.write_text(original, encoding="utf-8")
    for resp in ("", "no", "si", "APLICAR?"):
        assert hm.aplicar_propuesta(_propuesta(tmp_path), perf, confirmar=lambda _, r=resp: r, log=lambda *_: None) is None
    assert perf.read_text(encoding="utf-8") == original
    assert not list(tmp_path.glob("*.harness-bak-*"))
    # sin terminal la CLI se niega sin preguntar
    assert hm.main(["--apply-proposal", str(_propuesta(tmp_path)), "--perfiles", str(perf)]) == 2
    assert perf.read_text(encoding="utf-8") == original
    # una propuesta de proveedores simulados nunca se aplica
    p = _propuesta(tmp_path)
    d = json.loads(p.read_text(encoding="utf-8"))
    d["proveedor"] = "simulado"
    p.write_text(json.dumps(d), encoding="utf-8")
    assert hm.aplicar_propuesta(p, perf, confirmar=lambda _: "aplicar", log=lambda *_: None) is None
    assert perf.read_text(encoding="utf-8") == original


def test_p6b_apply_proposal_con_confirmacion_escribe_y_se_revierte(tmp_path):
    perf = tmp_path / "model_profiles.json"
    original = json.dumps({"jsonroto:1b": {"probe_version": 2, "recommended_mode": "structured", "reason": "sonda", "tools_rating": "fiable"},
                           "otro:1b": {"probe_version": 2, "recommended_mode": "native"}})
    perf.write_text(original, encoding="utf-8")
    copia = hm.aplicar_propuesta(_propuesta(tmp_path), perf, confirmar=lambda _: "aplicar", log=lambda *_: None)
    assert copia is not None and copia.exists()
    d = json.loads(perf.read_text(encoding="utf-8"))
    jr = d["jsonroto:1b"]
    assert jr["recommended_mode"] == "native" and jr["harness"]["previo"] == {"recommended_mode": "structured", "reason": "sonda"}
    assert set(jr["harness"]["ajustes"]) == {"tool_mode"}                 # lo «sin_evidencia» no se escribe
    assert jr["harness"]["ajustes"]["tool_mode"]["n"] == {"native": 67, "structured": 67}
    assert jr["tools_rating"] == "fiable" and d["otro:1b"] == {"probe_version": 2, "recommended_mode": "native"}
    assert d["nuevo:1b"] == {"harness": d["nuevo:1b"]["harness"]} and d["nuevo:1b"]["harness"]["ajustes"]["recordatorio_formato"]["valor"] is True
    # la ficha de la sonda sigue leyéndose igual (ProfileStore) y ahora recomienda native
    from app.agent.reliability import ProfileStore
    assert ProfileStore(perf).get("jsonroto:1b")["recommended_mode"] == "native"
    assert ProfileStore(perf).get("nuevo:1b") is None                     # sin sonda, el backend no cambia de modo por esto
    assert hm.main(["--revert-proposal", str(copia)]) == 0
    assert perf.read_text(encoding="utf-8") == original


def test_p6b_revertir_cuando_no_existia_la_config(tmp_path):
    perf = tmp_path / "sub" / "model_profiles.json"
    copia = hm.aplicar_propuesta(_propuesta(tmp_path), perf, confirmar=lambda _: "aplicar", log=lambda *_: None)
    assert perf.exists()
    assert hm.revertir_propuesta(copia, log=lambda *_: None)
    assert not perf.exists()


# ── CLI en modo simulado (puerta de CI) ──────────────────────────────────────────────────────────────────────────────────
def test_p6b_cli_ci_simulado_escribe_resultados_md_y_propuesta_sin_evidencia(tmp_path):
    salida = tmp_path / "harness-multi-sim-x.json"
    rc = hm.main(["--models", "a:1b,b:1b", "--suites", "code,tools", "--ci", "--solo", "corregir_off_by_one,simple-tiempo-0,no_call-0",
                  "--salida", str(salida)])
    assert rc == 0
    res = json.loads(salida.read_text(encoding="utf-8"))
    assert res["proveedor"] == "simulado" and len(res["unidades"]) == 2 * 2 * 3 and all(u["exito"] for u in res["unidades"])
    assert "no mide ningún modelo" in salida.with_suffix(".md").read_text(encoding="utf-8")
    props = list(tmp_path.glob("harness-perfiles-propuestos-*.json"))
    assert len(props) == 1
    prop = json.loads(props[0].read_text(encoding="utf-8"))
    assert all(a["estado"] == "sin_evidencia" for d in prop["modelos"].values() for a in d["ajustes"])
    # reanudar la misma orden no repite nada; con otro proveedor no se mezcla
    assert hm.main(["--models", "a:1b,b:1b", "--suites", "code,tools", "--ci", "--solo", "corregir_off_by_one,simple-tiempo-0,no_call-0",
                    "--salida", str(salida)]) == 0
    assert len(json.loads(salida.read_text(encoding="utf-8"))["unidades"]) == 12



# ── TELEMETRÍA: métricas de inferencia, herramientas y monitor ─────────────────────────────────────────────────────────
from eval import informe_telemetria as it  # noqa: E402
from eval import monitor as mo  # noqa: E402

USO = {"load_duration": 250_000_000, "prompt_eval_duration": 100_000_000, "eval_duration": 500_000_000, "total_duration": 900_000_000}
CLAVES_ANTES = {"modelo", "tool_mode", "temperatura", "suite", "tarea", "rep", "exito", "fallos", "rondas", "llamadas", "llamadas_por_herramienta",
                "errores", "segundos", "tokens_entrada", "tokens_salida", "tokens_fuente", "parada", "error", "commit", "muestras_otro"}


def test_tel_calculos_de_inferencia():
    c = hm.llamada_inferencia({"prompt_eval_count": 50, "eval_count": 10, **USO}, 1.0)
    assert c["carga_s"] == 0.25 and c["lectura_s"] == 0.1 and c["gen_s"] == 0.5 and c["ttft_s"] == 0.35 and c["ttft_aprox"]
    exacto = hm.llamada_inferencia({"eval_count": 10, "eval_duration": 10**9}, 2.0, streaming=True, ttft_s=0.2)
    assert exacto["ttft_s"] == 0.2 and exacto["ttft_aprox"] is False
    r = hm.resumen_inferencia([c, hm.llamada_inferencia({"prompt_eval_count": 150, "eval_count": 30, "prompt_eval_duration": 100_000_000,
                                                         "eval_duration": 1_500_000_000, "load_duration": 2_000_000_000}, 4.0)])
    assert r["lectura_tok_s"] == 1000.0 and r["generacion_tok_s"] == 20.0          # ponderado: 200 tok / 0,2 s; 40 tok / 2 s
    assert r["recargas"] == 1 and r["carga_s_max"] == 2.0 and r["pared_s_total"] == 5.0 and r["llamadas_modelo"] == 2
    vacio = hm.resumen_inferencia([hm.llamada_inferencia({"prompt_eval_count": 5}, 0.1)])
    assert vacio["generacion_tok_s"] is None and vacio["fuente"] == "sin tiempos del proveedor" and vacio["ttft_s"] == []


def test_tel_ollama_falso_con_tiempos_da_tok_s_carga_ttft_y_latencia_de_herramientas(fake, tmp_path):
    fake.uso_extra = USO
    res = _correr(fake, tmp_path, modelos=["bueno:1b"], tool_modes=["native"])
    code = [u for u in res["unidades"] if u["suite"] == "code"]
    tools = [u for u in res["unidades"] if u["suite"] == "tools"]
    for u in code + tools:
        i = u["inferencia"]
        assert i["generacion_tok_s"] == 20.0 and i["lectura_tok_s"] == 500.0 and i["ttft_aprox"] and set(i["ttft_s"]) == {0.35}
        assert i["llamadas_modelo"] >= 1 and i["carga_s_total"] == round(0.25 * i["llamadas_modelo"], 3) and i["fuente"].startswith("proveedor")
    for u in code:
        assert sum(d["n"] for d in u["herramientas"].values()) == u["llamadas"]
        assert all(d["ms"] and all(x >= 0 for x in d["ms"]) for d in u["herramientas"].values())     # latencia real (ms) de cada herramienta
    assert "recursos" not in code[0]                    # sin monitor no hay recursos
    ficha = res["modelos"]["bueno:1b"]["ficha"]
    assert ficha["tamano_gb"] == 1.0 and ficha["capacidades"] == ["completion", "tools"]


def test_tel_sin_monitor_el_banco_sigue_igual(fake, tmp_path):
    res = _correr(fake, tmp_path, modelos=["bueno:1b"], tool_modes=["native"])
    assert "telemetria" not in res
    for u in res["unidades"]:
        assert set(u) - {"inferencia", "herramientas"} <= CLAVES_ANTES        # solo campos nuevos derivados, ningún cambio en los de antes
        assert "recursos" not in u
        assert u["inferencia"]["generacion_tok_s"] is None                    # el falso de siempre no da *_duration: no se inventan
    assert hm.informe_md(res).startswith("# Banco multimodelo del harness (P6b)")
    assert not list(tmp_path.glob("telemetria-*"))


class _Bateria(mo.Sondas):
    """Sondas falsas de un Mac en batería a 30 W, sin psutil, sin powermetrics."""

    def __init__(self):
        super().__init__(run=lambda cmd, timeout=3.0: (1, ""), psutil_mod=None, plataforma="Darwin", which=lambda n: None, euid=501)

    def bateria(self):
        return {"voltaje_mv": 12000, "amperaje_ma": -2500, "externa": False, "carga_pct": 80}

    def procesos(self):
        return {"_fuente": "medido (falso)", "ollama": {"cpu_pct": 50.0, "rss_mb": 9000.0, "n": 2, "runner_rss_mb": 8800.0}}

    def memoria(self):
        return {"ram_total_mb": 49152, "ram_usada_mb": 30000, "swap_usada_mb": 0.0}

    def cpu_total(self):
        return 60.0

    def equipo(self):
        return {"so": "Darwin", "version_so": "27.0", "chip": "Apple M4 Max", "ram_gb": 48.0}


def test_tel_con_monitor_falso_recursos_por_unidad_e_informe(fake, tmp_path):
    fake.uso_extra = USO
    mon = mo.Monitor(0.2, sondas=_Bateria(), powermetrics="auto").iniciar()
    try:
        res = _correr(fake, tmp_path, modelos=["bueno:1b", "editmal:1b"], tool_modes=["native"], monitor=mon)
    finally:
        mon.parar()
    for u in res["unidades"]:
        r = u["recursos"]
        assert r["potencia_media_w"] == 30.0 and r["energia_j"] == pytest.approx(30.0 * r["segundos"], abs=0.05)
        assert "ioreg batería V·I" in r["energia_fuente"] and r["rss_ollama_pico_mb"] == 9000.0 and r["cpu_total_media_pct"] == 60.0
        assert r["energia_j_por_1k_tokens"] == pytest.approx(r["energia_j"] / (u["tokens_entrada"] + u["tokens_salida"]) * 1000, rel=1e-3)
    assert res["telemetria"]["monitor"]["powermetrics"] == "no disponible (no se encuentra powermetrics)"
    assert "recursos_activacion" in res["modelos"]["bueno:1b"]
    md, js = it.escribir(tmp_path / "r.json")
    texto = md.read_text(encoding="utf-8")
    agg = json.loads(js.read_text(encoding="utf-8"))
    g = next(x for x in agg["grupos"] if x["modelo"] == "editmal:1b" and x["suite"] == "code")
    assert g["generacion_tok_s"] == 20.0 and g["lectura_tok_s"] == 500.0 and g["potencia_media_w"] == 30.0 and g["errores"].get("edit_sin_coincidencia")
    assert g["ejemplos"]["edit_sin_coincidencia"] and g["ttft_fuente"].startswith("aproximado")
    assert agg["herramientas"]["edit_file"]["fallos"]["edit_sin_coincidencia"] >= 1 and agg["herramientas"]["edit_file"]["p50_ms"] is not None
    assert agg["ranking"]["code"][0]["modelo"] == "bueno:1b"
    for seccion in ("## 1. Equipo", "## 2. Modelos", "## 3. Resultados", "### Recursos y energía", "## 4. Herramientas", "## 5. Ranking",
                    "## 6. Recomendaciones", "## 7. Avisos", "## 8. Cómo se calcula"):
        assert seccion in texto
    assert "Apple M4 Max" in texto and "medido (ioreg batería V·I)" in texto and any(a.startswith("TTFT") for a in agg["avisos"])


def test_tel_har05_lleva_inferencia_ttft_real_y_herramientas():
    turno = {"tools": ["write_file"], "tool_calls": 1, "rounds": 2, "seconds": 3.0, "tokens_in": 100, "tokens_out": 40, "stop": "done", "ttft_s": 0.8,
             "rss_peak_mb": 321.0, "tool_ms": [["write_file", True, 12.5, ""], ["read_file", False, 3.0, "no se encontró"]],
             "inferencia": [{"carga_s": 0.0, "lectura_n": 100, "lectura_s": 0.2, "gen_n": 40, "gen_s": 1.0, "total_s": 1.3, "ttft_s": 0.2, "ttft_aprox": True}]}
    filas = hm.unidades_har05({"scenarios": [{"id": "e1", "ok": True, "turns": [turno]}]}, modelo="m", temperatura=None, rep=1)
    u = filas[0]
    assert u["inferencia"]["generacion_tok_s"] == 40.0 and u["inferencia"]["ttft_s"] == [0.8] and u["inferencia"]["ttft_aprox"] is False
    assert u["herramientas"]["write_file"]["ms"] == [12.5] and u["herramientas"]["read_file"]["ok"] == 0 and u["rss_backend_pico_mb"] == 321.0


def test_tel_cli_ci_con_monitor_escribe_informe_de_telemetria(tmp_path):
    salida = tmp_path / "r.json"
    rc = hm.main(["--models", "a:1b", "--ci", "--suites", "code", "--tool-modes", "native", "--salida", str(salida), "--monitor",
                  "--intervalo", "0.5", "--powermetrics", "no"])
    assert rc == 0
    md = (tmp_path / "telemetria-r.md").read_text(encoding="utf-8")
    assert "Proveedor SIMULADO" in md and "desactivado (--powermetrics no)" in md
    res = json.loads(salida.read_text(encoding="utf-8"))
    assert all("recursos" in u for u in res["unidades"])
    assert hm.main(["--informe", str(salida)]) == 0
