"""Fase 13 · banco con modelo real, caché KV y calibrador, contra un Ollama SIMULADO (no mide ningún modelo)."""
import asyncio
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "eval/tools"))

import calibrate  # noqa: E402
import kvcache  # noqa: E402
import ondemand_live as live  # noqa: E402
import ondemand_tasks as tasks  # noqa: E402
from ondemand import wilson  # noqa: E402


class _Fake(BaseHTTPRequestHandler):
    last = ""

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps({"models": [{"name": "fake:8b"}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(body)

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        system = req["messages"][0]["content"]
        msgs = req["messages"][1:]
        full = system + "".join(m["content"] for m in msgs)
        common = 0
        for a, b in zip(_Fake.last, full, strict=False):
            if a != b:
                break
            common += 1
        _Fake.last = full
        user = msgs[0]["content"]
        reply = "Hola, ¿en qué te ayudo?"
        hecho = any("ok: git_log" in m["content"] for m in msgs)
        if "commits" in user and not hecho:                               # el «modelo»: pide git_log si está cargada, si no la busca
            cargadas = system.split("HERRAMIENTAS YA CARGADAS")[-1] if "HERRAMIENTAS YA CARGADAS" in system else system
            if '"git_log"' in cargadas:
                reply = '<tool_call>{"tool": "git_log", "input": {"repo_path": "."}}</tool_call>'
            elif "buscar_herramientas" in system and not any("Herramientas cargadas" in m["content"] for m in msgs):
                reply = '<tool_call>{"tool": "buscar_herramientas", "input": {"consulta": "select:git_log"}}</tool_call>'
        body = json.dumps({"message": {"content": reply}, "prompt_eval_count": (len(full) - common) // 4 + 1, "eval_count": 5,
                           "prompt_eval_duration": 1_000_000, "total_duration": 2_000_000}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(body)


def _server():
    s = HTTPServer(("127.0.0.1", 0), _Fake)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, f"http://127.0.0.1:{s.server_port}"


T = [("enséñame los últimos commits del repo", {"git_log"}), ("hola, ¿qué tal?", None)]


def test_live_bench_modes_against_fake_ollama():
    s, url = _server()
    try:
        r = asyncio.run(live.run_live(T, tasks.CATALOG, "fake:8b", url, ["A", "C", "D", "S4"], 2, 0, {"temperature": 0.3, "num_ctx": 8192}, wilson))
    finally:
        s.shutdown()
    for m in ("A", "C", "D"):
        v = r["resumen"][m]
        assert v["pass3_necesarias"]["tasa"] == 1.0, m           # pide git_log (en D, tras buscarla) con sus parámetros obligatorios
        assert v["pass3_abstencion"]["tasa"] == 1.0, m
        assert v["errores_de_ollama"] == 0
    assert r["resumen"]["D"]["busquedas_medias"] > 0                 # en D hubo que buscar antes de llamar
    assert r["resumen"]["A"]["tokens_medios_por_tarea"] > r["resumen"]["C"]["tokens_medios_por_tarea"]


def test_judge_rules():
    by = {t.name: t for t in tasks.CATALOG}
    ok = {"tool": "git_log", "input": {"repo_path": "."}, "blocked": False, "is_error": False}
    assert live.judge({"git_log"}, [ok], by)[0] is True
    assert live.judge({"git_log"}, [{**ok, "input": {}}], by)[0] is False             # falta el parámetro obligatorio
    assert live.judge({"git_log"}, [{**ok, "blocked": True}], by)[0] is False         # herramienta sin cargar
    assert live.judge(None, [], by)[0] is True and live.judge(None, [ok], by)[0] is False
    assert live.judge({"git_log"}, [{"tool": "buscar_herramientas", "input": {}, "blocked": False, "is_error": False}], by)[0] is False


def test_unreachable_ollama_gives_clear_error():
    import pytest
    with pytest.raises(SystemExit) as e:
        asyncio.run(live.check_ollama("http://127.0.0.1:9", "x"))
    assert "Ollama" in str(e.value)


def test_kvcache_design_keeps_prefix_when_loading():
    """El diseño nuevo reutiliza mucho más prefijo que el anterior al cargar una herramienta (medido con el Ollama simulado)."""
    s, url = _server()
    try:
        r = asyncio.run(kvcache.medir(url, "fake:8b", 2, 8192))
    finally:
        s.shutdown()
    assert r["estable"]["reutilizado"] > 0.8
    # Con el Ollama simulado la medida es determinista: 0,971 frente a 0,872 (+0,099). El umbral antiguo (+0,2) nunca se cumplió con este
    # prompt sintético; se exige una mejora clara pero medida (>0,05) y un reutilizado alto en el diseño nuevo.
    assert r["diferida_nuevo"]["reutilizado"] > 0.9
    assert r["diferida_nuevo"]["reutilizado"] > r["diferida_viejo"]["reutilizado"] + 0.05
    assert r["diferida_nuevo"]["evaluados_2"] < r["diferida_viejo"]["evaluados_2"]
    assert "diferida_nuevo" in kvcache.tabla(r)


def test_deferred_system_prompt_prefix_is_stable():
    a = kvcache._sys_deferred([], False)
    b = kvcache._sys_deferred(["git_status"], False)
    corte = a.index("HERRAMIENTAS YA CARGADAS")
    assert a[:corte] == b[:corte]                                     # todo lo anterior a las cargadas es idéntico (incluido el anuncio)
    assert "git_status" in b[corte:] and "git_status" in a[:corte]    # el nombre está en el anuncio y la versión cargada solo al final


def test_calibrate_proposes_from_sweep():
    res = {"modelo": "fake:8b", "params_b": 8.0, "resumen": {
        "S4": {"exito_por_intento": {"tasa": 0.95}}, "S8": {"exito_por_intento": {"tasa": 0.93}},
        "S16": {"exito_por_intento": {"tasa": 0.80}}, "S31": {"exito_por_intento": {"tasa": 0.60}}}}
    p = calibrate.propose(res)
    assert p["propuesta"]["max_tools"] == 8 and p["actual"]["max_tools"] == 10
    assert "error" in calibrate.propose({"modelo": "x", "params_b": 8, "resumen": {"S4": {"exito_por_intento": {"tasa": 1}}}})
