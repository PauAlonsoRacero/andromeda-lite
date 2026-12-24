"""Lote BANCO-RAPIDO-CLASES · velocidad del banco multimodelo (eval/harness_multi.py + eval/harness_perfiles.py).

Petición de Pau (25-nov): el banco del 24-nov tardó ~7 h (5 modelos, 3 reps, 417 unidades/modelo) y una unidad se desbocó 2 h.
Con un Ollama FALSO local (127.0.0.1, sin red) se comprueba: perfiles rápido/estándar/completo con subconjunto estratificado FIJO e
IC de Wilson; cribado temprano (un modelo que no llama herramientas no paga las suites caras y queda «solo chat»); concurrencia de
peticiones al MISMO modelo sin un segundo modelo cargado; caché por digest del modelo (+ --forzar); repeticiones adaptativas; tope por
suite; ETA en la salida; registro de suites externas (API para el lote BENCH-ESCALA)."""
import asyncio
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from eval import harness_multi as hm  # noqa: E402
from eval import harness_perfiles as hp  # noqa: E402
from eval import tool_calling_eval as tce  # noqa: E402
from test_harness_multi import FakeOllama as _Base  # noqa: E402 — se reutiliza su guion de respuestas

CAPS = {"bueno:1b": ["completion", "tools"], "mudo:1b": ["completion", "tools"], "intermitente:1b": ["completion", "tools"],
        "sintools:1b": ["completion"]}


class Fake:
    """Ollama falso con digest por modelo, retardo opcional y registro de peticiones EN VUELO (concurrencia)."""

    def __init__(self, retardo: float = 0.0):
        self.cargados: set = set()
        self.max_cargados = 0
        self.chats: list = []
        self.digest = {m: "sha256:" + m.split(":")[0] * 3 for m in CAPS}
        self.retardo = retardo
        self.en_vuelo: list = []
        self.max_en_vuelo = 0
        self.max_modelos_en_vuelo = 0
        self.vistos: dict = {}
        self._lock = threading.Lock()
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, obj, code=200):
                b = (json.dumps(obj) + "\n").encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                try:
                    self.wfile.write(b)
                except OSError:
                    pass

            def do_GET(self):
                if self.path.startswith("/api/tags"):
                    return self._send({"models": [{"name": m, "model": m, "size": 10**9, "digest": fake.digest[m]} for m in CAPS]})
                if self.path.startswith("/api/ps"):
                    return self._send({"models": [{"name": m, "model": m, "size": 10**9} for m in sorted(fake.cargados)]})
                if self.path.startswith("/api/version"):
                    return self._send({"version": "0.40-falso"})
                return self._send({})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.path.startswith("/api/generate"):
                    if body.get("keep_alive") in (0, "0"):
                        fake.cargados.discard(body.get("model"))
                    return self._send({"done": True})
                if self.path.startswith("/api/show"):
                    return self._send({"capabilities": CAPS.get(body.get("model"), ["completion"]), "model_info": {}})
                if self.path.startswith("/api/chat"):
                    with fake._lock:
                        fake.cargados.add(body["model"])
                        fake.max_cargados = max(fake.max_cargados, len(fake.cargados))
                        fake.en_vuelo.append(body["model"])
                        fake.max_en_vuelo = max(fake.max_en_vuelo, len(fake.en_vuelo))
                        fake.max_modelos_en_vuelo = max(fake.max_modelos_en_vuelo, len(set(fake.en_vuelo)))
                        fake.chats.append(body["model"])
                    try:
                        if fake.retardo:
                            time.sleep(fake.retardo)
                        msg = fake.responder(body)
                    finally:
                        with fake._lock:
                            fake.en_vuelo.remove(body["model"])
                    return self._send({"message": {"role": "assistant", **msg}, "done": True, "prompt_eval_count": 50, "eval_count": 10})
                return self._send({}, 404)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def responder(self, body: dict) -> dict:
        modelo = body["model"]
        if modelo == "mudo:1b":                       # nunca usa herramientas: responde en texto
            return {"content": "Lo siento, no puedo hacer eso."}
        if modelo == "intermitente:1b":                # falla la PRIMERA vez cada caso simple-tiempo-*; la segunda acierta
            usuario = [m["content"] for m in body["messages"] if m.get("role") == "user"]
            c = next((x for x in tce.load() if usuario and x["prompt"] == usuario[-1]), None)
            if c is not None and c["id"].startswith("simple-tiempo"):
                clave = (c["id"], "structured" if body.get("format") else "native")
                with self._lock:
                    n = self.vistos.get(clave, 0)
                    self.vistos[clave] = n + 1
                if n == 0:
                    return {"content": "Ahora mismo no lo sé."}
        return _Base.responder(self, {**body, "model": "bueno:1b"})

    def cerrar(self):
        self.srv.shutdown()


@pytest.fixture()
def fake(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SINGLE_MODEL", "1")
    f = Fake()
    yield f
    f.cerrar()


def _correr(fake, tmp_path, **kw):
    params = dict(modelos=["bueno:1b"], suites=["code", "tools"], reps=1, tool_modes=["native", "structured"], temperaturas=[None],
                  salida=tmp_path / "r.json", proveedor="ollama", base=fake.url, log=lambda *_: None)
    params.update(kw)
    return asyncio.run(hm.ejecutar(**params))


# ── perfiles, subconjunto e IC ──────────────────────────────────────────────────────────────────────────────────────────
def test_perfiles_existen_y_rapido_es_una_repeticion():
    assert set(hp.PERFILES) == {"rapido", "estandar", "completo"}
    assert hp.PERFILES["rapido"]["reps"] == 1 and hp.PERFILES["completo"]["reps"] == 3
    assert hp.PERFILES["completo"]["rep_extra_max"] == 0 and hp.PERFILES["rapido"]["rep_extra_max"] >= 1


def test_subconjunto_estratificado_fijo_y_con_el_cribado_dentro():
    casos = tce.load()
    a = hp.subconjunto(casos, "tools", "rapido")
    b = hp.subconjunto(list(reversed(casos)), "tools", "rapido")
    assert [c["id"] for c in a] and {c["id"] for c in a} == {c["id"] for c in b}          # mismas tareas siempre (no depende del orden)
    cats = {hp.categoria("tools", c) for c in casos}
    assert cats == {hp.categoria("tools", c) for c in a}                                  # todas las categorías representadas
    assert set(hp.CRIBADO_IDS) <= {c["id"] for c in a}                                     # el cribado no se mide dos veces
    assert len(a) < len(casos) * 0.5
    assert len(hp.subconjunto(casos, "tools", "completo")) == len(casos)
    from eval import code_bench as cb
    code = hp.subconjunto(cb.cargar_tareas()[0], "code", "rapido")
    assert {hp.categoria("code", t) for t in code} == {"pagina", "corregir", "refactor"} and len(code) == 3


def test_wilson():
    lo, hi = hp.wilson(17, 20)
    assert 0.63 < lo < 0.65 and 0.94 < hi < 0.96
    assert hp.wilson(0, 0) == (None, None)
    lo, hi = hp.wilson(20, 20)
    assert hi == 1.0 and 0.83 < lo < 0.85


def test_repeticiones_adaptativas_solo_inestables_o_cerca_del_umbral():
    def u(t, ok, rep=1):
        return {"tarea": t, "exito": ok, "rep": rep}
    # inestable (mezcla) → se repite; estable → no
    us = [u("a", True), u("a", False, 2), u("b", True), u("b", True, 2)]
    assert hp.repeticiones_extra(us, umbral=None, max_extra=1, base_reps=2) == ["a"]
    # cerca del umbral (el IC lo contiene) → también las que fallaron
    us = [u(f"t{i}", i != 0) for i in range(8)]                  # 7/8: IC (0,53–0,98) contiene 0,85
    assert hp.repeticiones_extra(us, umbral=0.85, max_extra=1) == ["t0"]
    # lejos del umbral (todas bien con n grande) → nada
    us = [u(f"t{i}", True) for i in range(40)]
    assert hp.repeticiones_extra(us, umbral=0.5, max_extra=1) == []
    # tope de repeticiones extra
    us = [u("a", True), u("a", False, 2), u("a", True, 3)]
    assert hp.repeticiones_extra(us, umbral=None, max_extra=1, base_reps=2) == []


def test_concurrencia_por_defecto_segun_ram_y_respeta_ollama_num_parallel(monkeypatch):
    monkeypatch.delenv("OLLAMA_NUM_PARALLEL", raising=False)
    assert hp.concurrencia_por_defecto(8) == 2 and hp.concurrencia_por_defecto(32) == 3 and hp.concurrencia_por_defecto(64) == 4
    monkeypatch.setenv("OLLAMA_NUM_PARALLEL", "1")
    assert hp.concurrencia_por_defecto(64) == 1 and hp.limitar_concurrencia(4) == 1


def test_estimacion_por_perfil_y_eta():
    r, e, c = (hp.estimar(p, n_modelos=1)["minutos"] for p in ("rapido", "estandar", "completo"))
    assert r <= 10 and e <= 45 and c > e > r
    eta = hp.Eta({"tools": 10, "code": 2})
    eta.hecha("tools", 4.0)
    assert eta.restante_s() > 0 and "ETA" in eta.texto()


# ── banco con el Ollama falso ───────────────────────────────────────────────────────────────────────────────────────────
def test_perfil_rapido_mide_el_subconjunto_con_ic_en_el_informe(fake, tmp_path):
    res = _correr(fake, tmp_path, perfil="rapido")
    tools = [u for u in res["unidades"] if u["suite"] == "tools"]
    code = [u for u in res["unidades"] if u["suite"] == "code"]
    n_tools = len(hp.subconjunto(tce.load(), "tools", "rapido"))
    assert len(tools) == 2 * n_tools and len(code) == 2 * 3
    assert res["parametros"]["perfil"] == "rapido"
    md = hm.informe_md(res)
    assert "IC95" in md and "rapido" in md
    cl = res["modelos"]["bueno:1b"]["clase"]
    assert cl["clase"] == "adaptado" and cl["harness_version"] and cl["digest"] == fake.digest["bueno:1b"]


def test_cribado_fallido_no_mide_lo_caro_y_clasifica_solo_chat(fake, tmp_path):
    llamadas_har05 = []

    def runner(modelo, temp, solo, ruta=None):
        llamadas_har05.append(modelo)
        return {"scenarios": []}
    res = _correr(fake, tmp_path, modelos=["mudo:1b"], suites=["code", "tools", "har05"], perfil="rapido", har05_runner=runner)
    us = res["unidades"]
    assert not [u for u in us if u["suite"] == "code"]
    assert {u["tarea"] for u in us if u["suite"] == "tools"} == set(hp.CRIBADO_IDS)
    assert len(us) == 2 * len(hp.CRIBADO_IDS) and not llamadas_har05
    est = res["modelos"]["mudo:1b"]
    assert est["cribado"]["native"]["ok"] is False and est["cribado"]["structured"]["ok"] is False
    assert est["clase"]["clase"] == "solo_chat" and "cribado" in est["clase"]["motivo"]


def test_concurrencia_en_el_mismo_modelo_sin_segundo_modelo_cargado(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SINGLE_MODEL", "1")
    monkeypatch.delenv("OLLAMA_NUM_PARALLEL", raising=False)
    f = Fake(retardo=0.05)
    try:
        res = _correr(f, tmp_path, modelos=["bueno:1b", "intermitente:1b"], suites=["tools"], perfil="rapido", concurrencia=3,
                      tool_modes=["native"])
        assert f.max_en_vuelo >= 2                       # peticiones concurrentes de verdad
        assert f.max_modelos_en_vuelo == 1 and f.max_cargados == 1   # nunca dos modelos
        assert res["parametros"]["concurrencia"] == 3
        assert all(u["suite"] == "tools" for u in res["unidades"])
    finally:
        f.cerrar()


def test_concurrencia_limitada_por_ollama_num_parallel(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("OLLAMA_NUM_PARALLEL", "1")
    res = _correr(fake, tmp_path, suites=["tools"], perfil="rapido", concurrencia=4, tool_modes=["native"])
    assert res["parametros"]["concurrencia"] == 1 and fake.max_en_vuelo == 1


def test_cache_por_digest_no_repite_y_forzar_rehace(fake, tmp_path):
    cache = tmp_path / "cache"
    r1 = _correr(fake, tmp_path, perfil="rapido", cache_dir=cache, salida=tmp_path / "a.json")
    n1 = len(fake.chats)
    assert n1 > 0 and list(cache.glob("*.json"))
    r2 = _correr(fake, tmp_path, perfil="rapido", cache_dir=cache, salida=tmp_path / "b.json")
    assert len(fake.chats) == n1                                     # nada cambió → ninguna petición
    assert len(r2["unidades"]) == len(r1["unidades"]) and r2["modelos"]["bueno:1b"]["de_cache"]
    assert r2["modelos"]["bueno:1b"]["clase"]["clase"] == r1["modelos"]["bueno:1b"]["clase"]["clase"]
    _correr(fake, tmp_path, perfil="rapido", cache_dir=cache, salida=tmp_path / "c.json", forzar=True)
    n3 = len(fake.chats)
    assert n3 > n1                                                   # --forzar rehace
    fake.digest["bueno:1b"] = "sha256:otro"                          # el modelo cambió (nuevo pull) → se mide otra vez
    _correr(fake, tmp_path, perfil="rapido", cache_dir=cache, salida=tmp_path / "d.json")
    assert len(fake.chats) > n3
    # otro perfil o parámetros → otra clave
    assert hp.clave_cache(digest="x", tareas={"tools": "1"}, perfil="rapido", parametros={}) != \
        hp.clave_cache(digest="x", tareas={"tools": "1"}, perfil="estandar", parametros={})


def test_repeticion_adaptativa_en_el_banco(fake, tmp_path):
    res = _correr(fake, tmp_path, modelos=["intermitente:1b"], suites=["tools"], perfil="rapido", tool_modes=["native"])
    extra = [u for u in res["unidades"] if u.get("adaptativa")]
    assert extra and all(u["tarea"].startswith("simple-tiempo") and u["rep"] == 2 and u["exito"] for u in extra)
    assert not [u for u in res["unidades"] if u["rep"] == 2 and not u["tarea"].startswith("simple-tiempo")]


def test_tope_por_suite_corta_y_lo_anota(fake, tmp_path):
    res = _correr(fake, tmp_path, suites=["tools"], perfil="completo", tool_modes=["native"], tope_suite_s=0.000001)
    tools = [u for u in res["unidades"] if u["suite"] == "tools"]
    assert 1 <= len(tools) < len(tce.load())
    inc = [i for i in res.get("incidencias", []) if i["tipo"] == "tope_suite"]
    assert inc and inc[0]["suite"] == "tools" and inc[0]["omitidas"] > 0


def test_eta_en_la_salida(fake, tmp_path):
    lineas: list = []
    _correr(fake, tmp_path, suites=["tools"], perfil="rapido", tool_modes=["native"], log=lineas.append)
    assert any("ETA" in str(x) for x in lineas)


def test_registro_de_suites_externas(tmp_path):
    items = [{"id": f"e{i}", "categoria": "a" if i < 2 else "b"} for i in range(4)]

    async def unidad(item, chat, *, modelo, tool_mode, temperatura, rep):
        r = await chat([{"role": "user", "content": "hola"}], {})
        return {"exito": item["id"] != "e3", "segundos": 0.01, "detalle": {"respuesta": bool(r)}}
    hp.registrar_suite("eco_prueba", cargar=lambda: items, unidad=unidad, version="eco-1", concurrente=True, por_modo=True, umbral=0.5)
    try:
        assert "eco_prueba" in hm.suites_validas()
        res = asyncio.run(hm.ejecutar(modelos=["a"], suites=["eco_prueba"], reps=1, tool_modes=["native", "structured"],
                                      temperaturas=[None], salida=tmp_path / "s.json", proveedor="simulado", log=lambda *_: None))
        us = [u for u in res["unidades"] if u["suite"] == "eco_prueba"]
        assert len(us) == 8 and sum(u["exito"] for u in us) == 6
        assert res["comparabilidad"]["tareas_sha"]["eco_prueba"] == "eco-1"
        assert hp.subconjunto(items, "eco_prueba", "rapido")
    finally:
        hp.quitar_suite("eco_prueba")
    assert "eco_prueba" not in hm.suites_validas()


def test_cli_estimar_y_perfil(capsys):
    assert hm.main(["--models", "a,b", "--perfil", "rapido", "--estimar"]) == 0
    out = capsys.readouterr().out
    assert "rapido" in out and "min" in out


def test_cli_ci_perfil_rapido(tmp_path):
    rc = hm.main(["--models", "a", "--ci", "--perfil", "rapido", "--suites", "code,tools", "--salida", str(tmp_path / "x.json")])
    assert rc in (0, 1)
    d = json.loads((tmp_path / "x.json").read_text(encoding="utf-8"))
    assert d["parametros"]["perfil"] == "rapido"


def test_aplicar_clase_escribe_en_la_ficha(fake, tmp_path):
    res = _correr(fake, tmp_path, perfil="rapido")
    perfiles = tmp_path / "model_profiles.json"
    escritos = hm.aplicar_clases(res, perfiles, log=lambda *_: None)
    assert escritos == ["bueno:1b"]
    d = json.loads(perfiles.read_text(encoding="utf-8"))
    assert d["bueno:1b"]["harness"]["clase"]["clase"] == "adaptado"
    from app.core import model_class as mc
    r = mc.classify("bueno:1b", ["completion", "tools"], data=d, digest=fake.digest["bueno:1b"])
    assert r["class"] == "adaptado" and r["source"] == "bench"
