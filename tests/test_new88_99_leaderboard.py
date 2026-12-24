"""NEW-88 (comparador de modelos) y NEW-99 (leaderboard propio): por máquina sin mezclar, misma config para comparar, latencias
separadas (inferencia/runtime, prefill/decode, frío/caliente), versiones/hashes/seed registrados, externos sin ranking inventado y
el banco se niega a mandar casos a un Ollama que no es este equipo sin consentimiento."""
import json

import pytest

from eval import harness_multi as hm
from eval import leaderboard as lb

MAC = {"os": "Darwin", "machine": "arm64", "cpu": "Apple M4 Max", "ram_gb": 48.0, "acceleration": "metal", "hw_id": "mac1"}
WIN = {"os": "Windows", "machine": "AMD64", "cpu": "x", "gpu": "NVIDIA GeForce RTX 5070 Ti", "vram_gb": 16.0, "ram_gb": 32.0, "hw_id": "win1"}


def _u(modelo, exito, *, carga=0.0, rec=0, pared=2.0, modelo_s=1.5, seg=None):
    return {"modelo": modelo, "suite": "tools", "tarea": "t", "rep": 0, "tool_mode": "native", "temperatura": None, "exito": exito,
            "errores": {} if exito else {"otro": 1}, "segundos": seg if seg is not None else pared, "rondas": 1, "llamadas": 1,
            "tokens_entrada": 100, "tokens_salida": 10, "tokens_fuente": "proveedor",
            "inferencia": {"llamadas_modelo": 1, "llamadas_con_tiempos": 1, "carga_s_total": carga, "recargas": rec,
                           "lectura_tokens": 100, "lectura_s": 0.1, "generacion_tokens": 10, "generacion_s": 0.5,
                           "modelo_s_total": modelo_s, "pared_s_total": pared, "ttft_s": [carga + 0.1], "ttft_aprox": True},
            "recursos": {"rss_ollama_runner_pico_mb": 9000.0, "ram_pico_mb": 30000}}


def _res(hw, unidades, *, reps=1, perfil="rapido", conc=1, seed=None, proveedor="ollama"):
    p = {"perfil": perfil, "reps": reps, "suites": ["tools"], "tool_modes": ["native"], "temperaturas": ["perfil"], "num_ctx": None,
         "max_rondas": 12, "concurrencia": conc, "harness_version": "1.2-r3"}
    if seed is not None:
        p["seed"] = seed
    return {"herramienta": "eval.harness_multi", "proveedor": proveedor, "parametros": p, "unidades": unidades,
            "comparabilidad": {"tareas_sha": {"tools": "abc"}, "commit": "deadbeef", "hardware": hw, "ollama_version": "0.40"},
            "modelos": {m: {"digest": "d" * 64, "ficha": {"cuantizacion": "Q4_K_M"}} for m in {u["modelo"] for u in unidades}}}


def _escribe(tmp_path, nombre, res):
    p = tmp_path / nombre
    p.write_text(json.dumps(res), encoding="utf-8")
    return p


def test_maquinas_por_separado_y_objetivos(tmp_path):
    a = _escribe(tmp_path, "harness-multi-a.json", _res(MAC, [_u("m1", True), _u("m1", False)]))
    b = _escribe(tmp_path, "harness-multi-b.json", _res(WIN, [_u("m1", True), _u("m1", True)]))
    out = lb.construir([a, b])
    assert set(out["maquinas"]) == {"mac1", "win1"}
    assert out["maquinas"]["mac1"]["etiqueta"] == "Mac M4 Max 48 GB" and out["maquinas"]["win1"]["etiqueta"] == "Windows RTX 5070 Ti 16 GB"
    assert out["objetivos"] == {"mac-m4max-48": "medido", "win-rtx5070ti-16": "medido"}
    fm = out["maquinas"]["mac1"]["grupos"][0]["filas"][0]
    fw = out["maquinas"]["win1"]["grupos"][0]["filas"][0]
    assert (fm["n"], fm["exitos"]) == (2, 1) and (fw["n"], fw["exitos"]) == (2, 2)          # no se suman entre máquinas
    assert "no se combinan" in lb.NOTA_MAQUINAS
    solo_mac = lb.construir([a])
    assert solo_mac["objetivos"]["win-rtx5070ti-16"] == "sin medir"


def test_config_distinta_no_comparte_tabla(tmp_path):
    a = _escribe(tmp_path, "harness-multi-a.json", _res(MAC, [_u("m1", True)], reps=1))
    b = _escribe(tmp_path, "harness-multi-b.json", _res(MAC, [_u("m2", True)], reps=3))
    c = _escribe(tmp_path, "harness-multi-c.json", _res(MAC, [_u("m3", True)], conc=4))
    out = lb.construir([a, b, c])
    assert len(out["maquinas"]["mac1"]["grupos"]) == 3


def test_latencias_separadas_y_versiones(tmp_path):
    us = [_u("m1", True, carga=4.0, rec=1, pared=6.0, modelo_s=5.0), _u("m1", True, pared=2.0, modelo_s=1.5)]
    out = lb.construir([_escribe(tmp_path, "harness-multi-a.json", _res(MAC, us))])
    f = out["maquinas"]["mac1"]["grupos"][0]["filas"][0]
    la = f["latencia"]
    assert la["inferencia_s_media"] == 3.25 and la["runtime_s_media"] == 0.75               # (1+0.5)/2: pared − modelo
    assert la["prefill_tok_s"] == 1000.0 and la["decode_tok_s"] == 20.0
    assert la["frio"]["unidades"] == 1 and la["frio"]["carga_s_media"] == 4.0
    assert la["caliente"]["unidades"] == 1 and la["caliente"]["ttft_s_media"] == 0.1
    assert f["versiones"]["commit"] == "deadbeef" and f["versiones"]["digest"].startswith("d") and f["seed"] == "no fijada"
    assert f["repeticiones"] == 1 and f["fallos"] == 0 and f["memoria"]["ollama_rss_pico_mb"] == 9000.0
    out2 = lb.construir([_escribe(tmp_path, "harness-multi-s.json", _res(MAC, us, seed=42))])
    assert out2["maquinas"]["mac1"]["grupos"][0]["filas"][0]["seed"] == 42


def test_simulados_y_otros_formatos_se_omiten(tmp_path):
    s = _escribe(tmp_path, "harness-multi-sim.json", _res(MAC, [_u("m1", True)], proveedor="simulado"))
    o = _escribe(tmp_path, "otro.json", {"x": 1})
    out = lb.construir([s, o])
    assert not out["maquinas"] and len(out["omitidos"]) == 2


def test_externo_sin_metadatos_no_tiene_ranking():
    e = lb.EXTERNOS[0]
    assert e["estado"] == "no_accesible" and e["ranking"] is None
    r = lb.importar_externo({"url": "https://example.org/lb", "filas": [{"modelo": "x", "score": 1}]})
    assert r["estado"] == "rechazado" and r["ranking"] is None and r["filas"] is None
    ok = lb.importar_externo({"url": "u", "metodo": "m", "fecha": "2026-11", "version": "1", "licencia": "CC-BY-4.0", "filas": [1]})
    assert ok["estado"] == "importado" and ok["ranking"] is None


def test_comparador_solo_con_mismos_casos_y_maquina(tmp_path, capsys):
    a = _escribe(tmp_path, "harness-multi-a.json", _res(MAC, [_u("m1", True), _u("m2", False)]))
    b = _escribe(tmp_path, "harness-multi-b.json", _res(WIN, [_u("m3", True)]))
    out = lb.construir([a, b], modelos=["m1", "m2"])
    assert out["comparacion"]["comparable"] and out["comparacion"]["grupos"][0]["hw_id"] == "mac1"
    out = lb.construir([a, b], modelos=["m1", "m3"])                              # otra máquina: no se compara
    assert not out["comparacion"]["comparable"]
    dest = tmp_path / "res"
    assert lb.main([str(a), str(b), "--modelos", "m1,m2", "--guardar", "--destino", str(dest)]) == 0
    guardado = list(dest.glob("comparacion-modelos-*.json"))
    assert guardado and json.loads(guardado[0].read_text(encoding="utf-8"))["comparacion"]["comparable"]
    assert list(dest.glob("comparacion-modelos-*.md"))
    assert lb.main([str(a), str(b), "--modelos", "m1,m3"]) == 2


@pytest.mark.parametrize("url,local", [("127.0.0.1:11434", True), ("http://localhost:11434", True), ("http://[::1]:11434", True),
                                       ("", True), ("0.0.0.0:11434", True), ("http://192.168.1.20:11434", False),
                                       ("https://ollama.example.com", False), ("http://127.0.0.1.evil.com:11434", False)])
def test_es_local(url, local):
    assert hm.es_local(url) is local


def test_banco_no_manda_casos_a_un_ollama_remoto_sin_permiso(monkeypatch, capsys):
    llamado = []
    monkeypatch.setattr(hm.asyncio, "run", lambda *a, **k: llamado.append(1))
    assert hm.main(["--models", "x", "--url", "http://192.168.1.20:11434"]) == 2
    assert "permitir-remoto" in capsys.readouterr().out and not llamado
    from eval import evaluar
    assert evaluar.main(["--ollama", "http://10.0.0.5:11434", "--modo", "rapido"]) == 2
