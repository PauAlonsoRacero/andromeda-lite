"""Lote HARNESS-EVIDENCIA · T2: eval/harness_multi.py no vuelve a colgarse horas ni a medir lo que no aplica.

Evidencia (Mac, 24-nov): una unidad (phi3.5 · structured · code) tuvo el banco colgado 2 h con el Mac a 47,5/48 GB y térmico «Heavy»;
phi3.5 no declara «tools» y su modo native salió 0 % por «no admite herramientas» (no es una medida del modelo).
Con un Ollama FALSO local (127.0.0.1, sin red) se comprueba: (a) tope de tiempo por unidad → `parada: tiempo` y el banco sigue;
(b) /api/show sin «tools» → native «no aplicable» (no 0 %) y la propuesta dice structured; (c) RAM/térmico críticos → pausa y nota en el
informe; (d) tras cada modelo se libera con keep_alive 0 y /api/ps confirma que solo hay uno cargado."""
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
from test_harness_multi import FakeOllama as _Base  # noqa: E402 — se reutiliza su guion de respuestas

CAPS = {"bueno:1b": ["completion", "tools"], "sintools:1b": ["completion"], "lento:1b": ["completion", "tools"],
        "otro:1b": ["completion", "tools"]}


class Fake:
    def __init__(self, pegado: set | None = None):
        self.cargados: set = set(pegado or ())
        self.descargas: list = []
        self.chats: list = []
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
                    return self._send({"models": [{"name": m, "model": m, "size": 10**9} for m in CAPS]})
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
                        fake.descargas.append(body.get("model"))
                    return self._send({"done": True})
                if self.path.startswith("/api/show"):
                    return self._send({"capabilities": CAPS.get(body.get("model") or body.get("name"), []), "model_info": {}})
                if self.path.startswith("/api/chat"):
                    m = body["model"]
                    fake.cargados.add(m)
                    fake.chats.append((m, "native" if body.get("tools") else ("structured" if body.get("format") else "texto")))
                    if m == "sintools:1b" and body.get("tools"):
                        return self._send({"error": f"{m} does not support tools"}, 400)
                    if m == "lento:1b":
                        time.sleep(1.5)
                    msg = _Base.responder(fake, body)
                    return self._send({"message": {"role": "assistant", **msg}, "done": True, "prompt_eval_count": 5, "eval_count": 2})
                return self._send({}, 404)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def cerrar(self):
        self.srv.shutdown()


@pytest.fixture()
def fake(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SINGLE_MODEL", "1")
    f = Fake()
    yield f
    f.cerrar()


def _correr(fake, tmp_path, **kw):
    p = dict(modelos=["bueno:1b"], suites=["tools"], reps=1, tool_modes=["native", "structured"], temperaturas=[None],
             salida=tmp_path / "r.json", proveedor="ollama", base=fake.url, log=lambda *_: None, solo={"simple-tiempo-0", "no_call-0"},
             salud=lambda: {"estado": "ok"})
    p.update(kw)
    return asyncio.run(hm.ejecutar(**p))


def test_a_tope_por_unidad_cancela_registra_tiempo_y_sigue(fake, tmp_path):
    t0 = time.monotonic()
    res = _correr(fake, tmp_path, modelos=["lento:1b", "bueno:1b"], tool_modes=["native"], tope_unidad_s=0.4)
    assert time.monotonic() - t0 < 30
    lentas = [u for u in res["unidades"] if u["modelo"] == "lento:1b"]
    assert lentas and all(u["parada"] == "tiempo" and u["errores"].get("tiempo_agotado") == 1 and not u["exito"] for u in lentas)
    assert all(u["exito"] for u in res["unidades"] if u["modelo"] == "bueno:1b")      # el banco siguió con el siguiente modelo
    assert res["parametros"]["tope_unidad_s"] == 0.4
    assert "tiempo_agotado" in hm.informe_md(res)


def test_a_tope_por_defecto_y_cli(capsys):
    assert hm.TOPE_UNIDAD_S == 600
    with pytest.raises(SystemExit):
        hm.main(["--help"])
    ayuda = capsys.readouterr().out
    assert "--tope-unidad" in ayuda and "--pausa-max" in ayuda


def test_b_sin_capacidad_tools_native_no_aplica(fake, tmp_path):
    res = _correr(fake, tmp_path, modelos=["sintools:1b"])
    est = res["modelos"]["sintools:1b"]
    assert est["no_aplicable"]["native"].startswith("Ollama no declara")
    assert {u["tool_mode"] for u in res["unidades"]} == {"structured"}
    assert ("sintools:1b", "native") not in fake.chats                       # ni una petición native
    assert "native" not in res["resumen"]["sintools:1b"] and "no aplicable" in hm.informe_md(res)
    prop = hm.proponer(res, {"min_n": 2})
    tm = {a["ajuste"]: a for a in prop["modelos"]["sintools:1b"]["ajustes"]}["tool_mode"]
    assert tm["estado"] == "propuesto" and tm["valor"] == "structured" and "no declara" in tm["motivo"]


def test_b_resultado_antiguo_con_no_admite_herramientas_no_cuenta_como_0(tmp_path):
    u = lambda tm, ok, err=None: {**hm._vacia("phi:1b", tm, None, "tools", "c", 1), "exito": ok, "error": err,  # noqa: E731
                                  "errores": {"error_proveedor": 1} if err else {}}
    res = {"unidades": [u("native", False, "OllamaRequestError: El modelo «phi:1b» no admite herramientas. Elige uno…")] * 3
           + [u("structured", True)] * 3}
    r = hm.resumir(res["unidades"])["phi:1b"]
    assert r["native@T=perfil"]["global"]["exito"] is None and r["native@T=perfil"]["global"]["no_aplicable"] == 3
    assert r["structured@T=perfil"]["global"]["exito"] == 1.0


def test_c_salud_critica_pausa_y_lo_anota(fake, tmp_path):
    estados = iter([{"estado": "critico", "motivos": ["RAM libre 0,5 GB"]}, {"estado": "critico", "motivos": ["térmico Heavy"]}]
                   + [{"estado": "ok"}] * 100)
    esperas: list = []
    res = _correr(fake, tmp_path, tool_modes=["native"], salud=lambda: next(estados), dormir=lambda s: esperas.append(s),
                  pausa_max_s=60, pausa_paso_s=10)
    assert esperas == [10, 10]
    inc = res["incidencias"]
    assert inc and inc[0]["tipo"] == "salud_critica" and "RAM libre" in " ".join(inc[0]["motivos"]) and inc[0]["reanudado"]
    assert all(u.get("salud") != "critico" for u in res["unidades"])
    assert "Incidencias" in hm.informe_md(res)


def test_c_salud_critica_persistente_mide_igual_y_marca(fake, tmp_path):
    res = _correr(fake, tmp_path, tool_modes=["native"], salud=lambda: {"estado": "critico", "motivos": ["swap 12 GB"]},
                  dormir=lambda s: None, pausa_max_s=20, pausa_paso_s=10)
    assert res["unidades"] and all(u.get("salud") == "critico" for u in res["unidades"])
    assert res["incidencias"][0]["reanudado"] is False


def test_c_evaluar_salud_umbrales():
    assert hm.evaluar_salud({"ram_total_mb": 49152, "ram_usada_mb": 48640, "swap_usada_mb": 12288})["estado"] == "critico"
    assert hm.evaluar_salud({"ram_total_mb": 49152, "ram_usada_mb": 30000, "termico": {"presion": "Heavy"}})["estado"] == "critico"
    assert hm.evaluar_salud({"ram_total_mb": 49152, "ram_usada_mb": 30000, "presion_memoria": "critica"})["estado"] == "critico"
    assert hm.evaluar_salud({"ram_total_mb": 49152, "ram_usada_mb": 30000, "termico": {"limite_velocidad_pct": 100}})["estado"] == "ok"
    assert hm.evaluar_salud({})["estado"] == "desconocido"


def test_d_libera_el_modelo_y_comprueba_ps(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SINGLE_MODEL", "0")      # aunque el control de un solo LLM esté apagado, el banco libera
    f = Fake(pegado={"otro:1b"})                            # un modelo ajeno ya cargado
    try:
        res = _correr(f, tmp_path, modelos=["bueno:1b", "lento:1b"], tool_modes=["native"], solo={"no_call-0"})
    finally:
        f.cerrar()
    assert "otro:1b" in f.descargas and "bueno:1b" in f.descargas and "lento:1b" in f.descargas
    for m in ("bueno:1b", "lento:1b"):
        assert res["modelos"][m]["cargados_al_empezar"] == [m] or res["modelos"][m]["cargados_al_empezar"] == []
        assert res["modelos"][m]["liberado"] is True
    assert f.cargados == set()
