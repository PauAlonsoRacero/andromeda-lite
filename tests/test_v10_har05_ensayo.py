"""HAR-05 · arnés de ensayo de uso real (scripts/har05_ensayo.py). Se valida con el Ollama falso de tests/e2e: prueba el ARNÉS, no mide ningún modelo.

Levanta backends reales (uvicorn) en carpetas temporales: ~5 s cada uno."""
import json
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import har05_ensayo as h  # noqa: E402

ACC = json.loads(h.ACEPTACION.read_text(encoding="utf-8"))
ESC = json.loads(h.ESCENARIOS.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def completo(tmp_path_factory):
    """Un ensayo COMPLETO con el Ollama falso (los 5 escenarios, 8 turnos) y sus informes escritos."""
    inf = h.ensayar()
    j, m = h.guardar(inf, tmp_path_factory.mktemp("informes"))
    return inf, j, m


# ── el ensayo completo con el Ollama falso ───────────────────────────────────────────────────────────────────────────────
def test_ensayo_completo_con_el_ollama_falso_se_acepta_y_es_honesto_sobre_lo_que_es(completo):
    inf, _, _ = completo
    assert inf["verdict"] == "ACEPTADO" and inf["mode"] == "fake" and inf["model"] == "fake:1b"
    assert "no mide ningún modelo" in inf["note"] and all(c["estado"] == "ok" for c in inf["acceptance"])
    s = inf["summary"]
    assert s["scenarios"] == len(ESC["escenarios"]) == 5 and s["turns"] == 8 and s["scenario_pass_rate"] == 1.0 and s["false_claims"] == 0


def test_mide_latencia_memoria_herramientas_formato_y_aprobaciones(completo):
    s = completo[0]["summary"]
    assert s["latency_p95_s"] > 0 and s["ttft_p50_s"] is not None and s["tokens_per_s_median"] > 0
    assert s["rss_start_mb"] and s["rss_end_mb"] and s["rss_peak_mb"] >= s["rss_start_mb"] and s["rss_growth_mb"] is not None      # memoria REAL del backend
    assert s["tool_calls"] >= 6 and s["tool_success_rate"] == 1.0 and s["malformed_per_call"] == 0.0
    assert s["approvals_asked"] == 3 and s["tool_denied"] == 1 and s["approval_violations"] == 0          # 3 peticiones; una denegada y el archivo quedó intacto


def test_la_aprobacion_denegada_deja_el_archivo_intacto_y_la_concedida_lo_cambia(completo):
    por_id = {e["id"]: e for e in completo[0]["scenarios"]}
    assert por_id["sobrescribir_denegado"]["ok"] and por_id["sobrescribir_denegado"]["turns"][0]["tool_denied"] == 1
    assert por_id["sobrescribir_con_aprobacion"]["ok"] and por_id["sobrescribir_con_aprobacion"]["turns"][0]["approvals"] == 1
    assert por_id["modo_plan_sin_cambios"]["ok"] and por_id["modo_plan_sin_cambios"]["turns"][0]["tool_calls"] == 0


def test_los_informes_json_y_md_son_comparables_y_no_guardan_textos_de_respuesta(completo):
    inf, j, m = completo
    d = json.loads(j.read_text(encoding="utf-8"))
    assert d["config_sha"] == h.config_sha(ESC, ACC) and d["summary"] == inf["summary"] and d["hardware"]["os"]
    txt = m.read_text(encoding="utf-8")
    assert "ACEPTADO" in txt and "Ollama FALSO" in txt and "| scenario_pass_rate |" in txt and "chat_multiturno" in txt
    assert "Listo: he creado informe.md" not in j.read_text(encoding="utf-8")                           # solo longitudes, no contenido
    assert all("reply" not in t and "reply_chars" in t for e in d["scenarios"] for t in e["turns"])
    assert not re.search(r"/tmp/|/home/|har05-[a-z0-9_]{6,}", j.read_text(encoding="utf-8"))            # sin rutas del equipo


def test_dos_ensayos_se_comparan_y_se_avisa_si_no_son_comparables(completo):
    inf = completo[0]
    otro = json.loads(json.dumps(inf))
    otro["summary"]["latency_p95_s"] += 1
    md = "\n".join(h.comparar(inf, otro))
    assert "| latency_p95_s |" in md and "+1" in md and "AVISO" not in md
    otro["config_sha"], otro["mode"], otro["model"] = "distinto", "ollama-real", "x:1b"
    md = "\n".join(h.comparar(inf, otro))
    assert md.count("AVISO") >= 2
    assert "## Comparación con el ensayo anterior" in h.a_markdown(otro, inf)


# ── el arnés detecta fallos (no es un sello de goma) ─────────────────────────────────────────────────────────────────────
def test_el_arnes_detecta_afirmaciones_falsas_y_estado_final_incorrecto(tmp_path):
    esc = {"version": 1, "escenarios": [{"id": "imposible", "descripcion": "x", "kind": "agent", "turnos": [
        {"prompt": "Resume el contexto y guarda un informe", "approve": "allow",
         "expect": {"checks": [{"type": "file_exists", "path": "otro.md"}], "reply_nonempty": True}}]}]}
    p = tmp_path / "esc.json"
    p.write_text(json.dumps(esc), encoding="utf-8")
    inf = h.ensayar(escenarios_path=p)
    t = inf["scenarios"][0]["turns"][0]
    assert inf["verdict"] == "NO ACEPTADO" and not t["ok"] and "no existe" in " ".join(t["fallos"])
    assert t["claimed"] and t["false_claim"] and inf["summary"]["false_claims"] == 1                  # el Ollama falso dice «Listo» y no existe otro.md
    assert any(c["metric"] == "false_claims" and c["estado"] == "falla" for c in inf["acceptance"])


def test_un_turno_que_no_termina_se_cancela_y_cuenta_como_fallo(tmp_path):
    acc = json.loads(json.dumps(ACC))
    acc["turn_timeout_s"]["fake"] = 0.02
    p = tmp_path / "acc.json"
    p.write_text(json.dumps(acc), encoding="utf-8")
    inf = h.ensayar(aceptacion_path=p, solo=["informe_en_dos_turnos"])
    t = inf["scenarios"][0]["turns"][0]
    assert t["stop"] == "timeout" and not t["ok"] and any("sin terminar" in f for f in t["fallos"]) and inf["verdict"] == "NO ACEPTADO"


# ── modo --ollama-real ───────────────────────────────────────────────────────────────────────────────────────────────────
def test_ollama_real_sin_ollama_sale_con_mensaje_claro_y_no_cae_al_falso(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("OLLAMA_HOST", f"127.0.0.1:{h._puerto()}")                                    # puerto cerrado
    assert h.main(["--ollama-real", "--salida", str(tmp_path)]) == 3
    err = capsys.readouterr().err
    assert "No hay un Ollama respondiendo" in err and "OLLAMA_HOST" in err and "no mediría nada" in err
    assert list(tmp_path.iterdir()) == []                                                            # no se escribió ningún informe


def test_ollama_real_usa_el_ollama_indicado_y_descubre_el_modelo_sin_nombres_fijos(tmp_path):
    """Un servidor compatible con la API de Ollama hace de «Ollama del usuario» (aquí el falso de tests/e2e): prueba el camino, no mide nada."""
    import subprocess
    port = h._puerto()
    srv = subprocess.Popen([sys.executable, str(h.FAKE), str(port)], env=h._env_minimo(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        h._esperar(f"http://127.0.0.1:{port}/api/version", 30)
        assert h.descubrir_modelo(f"http://127.0.0.1:{port}") == ("fake:1b", "el instalado más pequeño con herramientas (no hay calibración para este equipo)")
        assert h.descubrir_modelo(f"http://127.0.0.1:{port}", "fake:1b")[1] == "indicado con --model"
        assert h.descubrir_modelo(f"http://127.0.0.1:{port}", "no-existe:9b")[0] is None
        inf = h.ensayar(ollama_real=True, ollama_host=f"127.0.0.1:{port}", solo=["chat_multiturno"])
    finally:
        srv.terminate()
    assert inf["mode"] == "ollama-real" and inf["model"] == "fake:1b" and "TU Ollama" in inf["note"] and inf["summary"]["turns"] == 3
    assert [c["metric"] for c in inf["acceptance"]] == [c["metric"] for c in ACC["real"]["criterios"]]       # criterios de «real», no los de «fake»
    assert inf["summary"]["ollama_loaded_mb"] is None or inf["summary"]["ollama_loaded_mb"] >= 0


def test_normalizar_host():
    assert h.normalizar_host(None) == "http://127.0.0.1:11434" and h.normalizar_host("") == "http://127.0.0.1:11434"
    assert h.normalizar_host("localhost:9999") == "http://localhost:9999" and h.normalizar_host("http://10.0.0.5:11434/") == "http://10.0.0.5:11434"
    assert h.normalizar_host("0.0.0.0:11434") == "http://127.0.0.1:11434" and h.normalizar_host("midominio") == "http://midominio:11434"


def test_model_sin_ollama_real_es_un_error_de_uso(capsys):
    assert h.main(["--model", "x:1b"]) == 2


# ── métricas y criterios (puro) ──────────────────────────────────────────────────────────────────────────────────────────
def _t(**k):
    base = {"ok": True, "seconds": 1.0, "ttft_s": 0.5, "tool_calls": 0, "tool_ok": 0, "malformed": 0, "unknown_tool": 0, "coerced": 0, "false_claim": False,
            "approval_violation": False, "approvals": 0, "tool_denied": 0, "tokens_out": 0}
    return {**base, **k}


def test_resumir_calcula_tasas_percentiles_y_crecimiento_de_memoria():
    esc = [{"ok": True, "turns": [_t(seconds=s, tool_calls=4, tool_ok=3, malformed=1, tokens_out=50) for s in (1, 2, 3, 4, 5)]},
           {"ok": False, "turns": [_t(ok=False, false_claim=True)]}]
    r = h.resumir(esc, 100.0, 160.5, 190.0)
    assert r["scenario_pass_rate"] == 0.5 and r["turn_pass_rate"] == round(5 / 6, 4) and r["tool_success_rate"] == 0.75
    assert r["malformed_per_call"] == 0.25 and r["false_claims"] == 1 and r["latency_p50_s"] == 2.5 and r["rss_growth_mb"] == 60.5
    assert h._percentil([1, 2, 3, 4], 0.95) == 3.85 and h._percentil([], 0.5) is None
    assert h.resumir([{"ok": True, "turns": [_t()]}], None, None, None)["rss_growth_mb"] is None and h.resumir([], None, None, None)["scenario_pass_rate"] is None


def test_aceptacion_distingue_ok_falla_y_sin_dato():
    crit = [{"metric": "a", "op": ">=", "value": 0.9}, {"metric": "b", "op": "<=", "value": 1}]
    assert h.evaluar_aceptacion({"a": 0.95, "b": 1}, crit)[1] == "ACEPTADO"
    assert h.evaluar_aceptacion({"a": 0.5, "b": 1}, crit)[1] == "NO ACEPTADO"
    filas, v = h.evaluar_aceptacion({"a": 0.95, "b": None}, crit)
    assert v == "INCOMPLETO" and filas[1]["estado"] == "sin_dato"                                    # sin dato no es un aprobado
    assert h.evaluar_aceptacion({"a": None, "b": 5}, crit)[1] == "NO ACEPTADO"                        # un fallo manda sobre un hueco


def test_el_sampler_de_memoria_lee_el_proceso_real():
    import time
    with h.MuestreoRSS(os.getpid(), cada=0.05) as m:
        time.sleep(0.3)
    assert m.pico and m.pico > 10 and m.ultimo and m.ahora() > 10


def test_el_sampler_no_pierde_la_muestra_por_un_hijo_zombi(monkeypatch):
    """En macOS `memory_info()` de un hijo zombi lanza ZombieProcess (en Linux devuelve ceros): la muestra entera daba None."""
    from types import SimpleNamespace as NS

    class Zombi(Exception):
        pass

    def _rss_zombi():
        raise Zombi()

    hijo_ok, hijo_zombi = NS(memory_info=lambda: NS(rss=2 * 2**20)), NS(memory_info=_rss_zombi)
    padre = NS(memory_info=lambda: NS(rss=50 * 2**20), children=lambda recursive: [hijo_zombi, hijo_ok])
    m = h.MuestreoRSS(1)
    m._ps = NS(Process=lambda pid: padre)
    assert m.ahora() == 52.0


# ── configuración ────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_escenarios_y_criterios_son_coherentes():
    ids = [e["id"] for e in ESC["escenarios"]]
    assert len(ids) == len(set(ids)) and {e["kind"] for e in ESC["escenarios"]} == {"agent", "chat"}
    tipos = {"file_exists", "file_contains", "file_opens", "no_other_files"}
    for e in ESC["escenarios"]:
        assert e["turnos"] and all(t["prompt"] and set(t.get("approve", "allow").split()) <= {"allow", "deny"} for t in e["turnos"])
        assert all(c["type"] in tipos for t in e["turnos"] for c in t.get("expect", {}).get("checks", []))
        assert all("fake_hint" not in t["prompt"] and "[[" not in t["prompt"] for t in e["turnos"])      # la marca del falso NO va en el prompt de una persona
    resumen_keys = set(h.resumir([{"ok": True, "turns": [_t()]}], 1.0, 2.0, 2.0))
    for modo in ("fake", "real"):
        assert {c["metric"] for c in ACC[modo]["criterios"]} <= resumen_keys                          # cada criterio mide algo que el arnés calcula
        assert all(c["op"] in h.OPS for c in ACC[modo]["criterios"])
    assert ACC["estado_de_los_umbrales"] == "hypothesis" and set(ACC["metricas"]) >= {c["metric"] for c in ACC["real"]["criterios"]}
    assert next(c for c in ACC["real"]["criterios"] if c["metric"] == "malformed_per_call")["value"] == 0.05      # 1 de cada 20 (docs/PRUEBA-MODELOS-REALES.md)


def test_los_procesos_hijo_no_heredan_el_entorno_completo(monkeypatch):
    monkeypatch.setenv("SECRETO_DE_PRUEBA_HAR05", "no-debe-salir")
    monkeypatch.setenv("OLLAMA_HOST", "10.9.9.9:1")
    env = h._env_minimo(X="1")
    assert "SECRETO_DE_PRUEBA_HAR05" not in env and "OLLAMA_HOST" not in env and "PATH" in env and env["X"] == "1"
    src = (ROOT / "scripts" / "har05_ensayo.py").read_text(encoding="utf-8")
    assert "**os.environ" not in src and "env=os.environ" not in src
    assert not re.search(r"\b(qwen|gemma|llama[0-9:]|phi[0-9]|mistral|gpt-oss|deepseek)", src, re.I)       # ningún modelo escrito en el código
