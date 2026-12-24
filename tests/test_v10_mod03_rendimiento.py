"""MOD-03: banco reproducible de rendimiento de inferencia + evidencia asociada a cada valor por defecto.
Se prueba con un Ollama falso en un hilo: NO es una medición de ningún modelo real."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.core import inference_evidence as ev
from app.core import inference_tuning as it
from eval import inference_bench as ib


class _Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps({"models": [{"name": "falso:1b", "size": 2_000_000_000, "size_vram": 1_500_000_000}]}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        req = json.loads(self.rfile.read(n))
        self.server.visto.append(req)
        self.send_response(200); self.send_header("Content-Type", "application/x-ndjson"); self.end_headers()
        for t in ("Ho", "la", " mundo"):
            self.wfile.write((json.dumps({"response": t, "done": False}) + "\n").encode()); self.wfile.flush()
        self.wfile.write((json.dumps({"response": "", "done": True, "eval_count": 30, "eval_duration": 1_000_000_000,
                                      "prompt_eval_count": 100, "prompt_eval_duration": 500_000_000, "load_duration": 200_000_000}) + "\n").encode())


@pytest.fixture
def fake():
    srv = HTTPServer(("127.0.0.1", 0), _Fake)
    srv.visto = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", srv
    srv.shutdown()


def test_matriz_es_pura_y_completa():
    m = ib.build_matrix(["a:1b", "b:2b"], ctxs=[2048, 4096], prompts=["short", "long"])
    assert len(m) == 2 * 2 * 2 and {c["prompt"] for c in m} == {"short", "long"}
    assert ib.build_matrix(["a:1b"], ctxs=[2048], prompts=["short"]) == [{"model": "a:1b", "num_ctx": 2048, "prompt": "short"}]


def test_un_ensayo_mide_ttft_tokens_por_segundo_y_memoria(fake):
    url, srv = fake
    r = ib.run_trial(url, {"model": "falso:1b", "num_ctx": 2048, "prompt": "short"}, keep_alive="5m")
    assert r["ttft_ms"] > 0 and r["tokens_per_s"] == pytest.approx(30.0) and r["prompt_tokens_per_s"] == pytest.approx(200.0)
    assert r["load_ms"] == pytest.approx(200.0) and r["vram_bytes"] == 1_500_000_000
    assert srv.visto[0]["options"]["num_ctx"] == 2048 and srv.visto[0]["keep_alive"] == "5m"
    assert srv.visto[0]["options"].get("temperature") == 0 and srv.visto[0]["options"].get("seed") == ib.SEED     # reproducible


def test_informe_lleva_fecha_hardware_y_repeticiones(fake, tmp_path):
    url, _ = fake
    rep = ib.run_bench(url, ib.build_matrix(["falso:1b"], ctxs=[2048], prompts=["short", "long"]), reps=2, server_config={"flash_attention": "1", "kv_cache_type": "f16"}, source="simulated")
    assert rep["source"] == "simulated" and "NO es una medición" in rep["note"] and rep["date"] and rep["hardware"]["hw_id"]
    assert rep["server_config"] == {"flash_attention": "1", "kv_cache_type": "f16"}
    assert len(rep["results"]) == 2 and all(len(x["trials"]) == 2 and x["median"]["tokens_per_s"] > 0 for x in rep["results"])
    out = ib.save(rep, tmp_path)
    assert out.name.startswith("inference-sim-") and json.loads(out.read_text(encoding="utf-8"))["results"]


def test_real_y_simulado_no_se_mezclan(fake, tmp_path):
    url, _ = fake
    rep = ib.run_bench(url, ib.build_matrix(["falso:1b"], ctxs=[2048], prompts=["short"]), reps=1, source="real")
    assert ib.save(rep, tmp_path).name.startswith("inference-live-falso_1b-")
    with pytest.raises(ValueError):
        ib.save(dict(rep, source="otro"), tmp_path)


def test_no_se_toca_el_ollama_del_usuario_sin_consentimiento():
    with pytest.raises(PermissionError):
        ib.spawn_ollama({"OLLAMA_FLASH_ATTENTION": "1"}, port=11999, consent=False)
    assert ib.spawn_env({"flash_attention": "1", "kv_cache_type": "q8_0"}) == {"OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0"}
    assert ib.spawn_env({"kv_cache_type": "f16"}) == {"OLLAMA_KV_CACHE_TYPE": "f16"}


# ── evidencia asociada a los valores por defecto ───────────────────────────────────────────────────────────────────────────
def test_todo_valor_por_defecto_esta_declarado_con_su_evidencia():
    declarados = {e["key"] for e in ev.load()["defaults"]}
    esperados = set(ev.default_keys())
    assert esperados <= declarados, f"valores sin declarar: {sorted(esperados - declarados)}"
    assert {f"ctx>={m}GB" for m, _ in it._CTX_POR_MEMORIA} <= declarados


def test_medido_exige_archivo_modelo_y_hardware_reales(tmp_path):
    res = tmp_path / "res"; res.mkdir()
    (res / "inference-live-m_1-x.json").write_text(json.dumps({"source": "real", "hardware": {"hw_id": "abc"}, "results": [{"model": "m:1", "num_ctx": 4096}]}), encoding="utf-8")
    ok = {"key": "k", "status": "measured", "result_file": "inference-live-m_1-x.json", "model": "m:1", "hw_id": "abc", "num_ctx": 4096}
    assert ev.check_entry(ok, res) == []
    assert ev.check_entry({**ok, "result_file": "no-existe.json"}, res)
    assert ev.check_entry({**ok, "hw_id": "otro"}, res)                       # no se compara entre equipos distintos
    assert ev.check_entry({**ok, "model": "otro:7b"}, res)                    # no se generaliza a otro modelo
    sim = tmp_path / "res2"; sim.mkdir()
    (sim / "inference-sim-x.json").write_text(json.dumps({"source": "simulated", "hardware": {"hw_id": "abc"}, "results": [{"model": "m:1", "num_ctx": 4096}]}), encoding="utf-8")
    assert ev.check_entry({**ok, "result_file": "inference-sim-x.json"}, sim)  # una simulación no es evidencia


def test_hipotesis_declaradas_no_pueden_aumentar():
    d = ev.load()
    n = sum(1 for e in d["defaults"] if e["status"] == "hypothesis")
    assert n <= d["max_hypotheses"], "hay más valores sin medir que el techo acordado"
    assert not ev.problems(), ev.problems()


def test_tabla_segura_solo_devuelve_lo_medido_para_ese_modelo_y_equipo():
    tabla = {"defaults": [], "safe_configs": [{"model": "m:1", "hw_id": "abc", "num_ctx": 4096, "kv_cache_type": "f16", "flash_attention": "1", "result_file": "x"}]}
    assert ev.safe_config("m:1", "abc", tabla)["num_ctx"] == 4096
    assert ev.safe_config("m:2", "abc", tabla) is None and ev.safe_config("m:1", "otro", tabla) is None


def test_variables_de_ollama_solo_si_la_app_lo_lanza_o_hay_consentimiento():
    env = {"OLLAMA_FLASH_ATTENTION": "1"}
    assert ev.server_env_to_apply(env, launched_by_app=True, consent=False) == env
    assert ev.server_env_to_apply(env, launched_by_app=False, consent=True) == env
    assert ev.server_env_to_apply(env, launched_by_app=False, consent=False) == {}
