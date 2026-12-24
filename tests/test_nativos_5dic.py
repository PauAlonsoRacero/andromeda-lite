"""Etiqueta «nativo Andromeda»: criterios explícitos, rendimiento guardado, caducidad por digest y que NO se invente para modelos sin medir."""
import json

from app.core import model_class as MC
from eval import certificar_nativos as CN


def _bloque(exito=0.93, fallidas=0.06, limites=1.0, errores=0, truncadas=0, tg=40.0, sh=1.0, cap=0.9, estado="ok"):
    d = {"n": 15, "exito": {"puntuacion": exito}, "tasa_llamada_fallida": fallidas, "por_categoria": {"limites": {"puntuacion": limites}},
         "errores_o_timeouts": errores, "truncadas": truncadas, "tokens_s_generacion": tg, "sin_herramientas_no_llama": {"puntuacion": sh},
         "pared_s_p50": 4.0, "pared_s_p95": 9.0, "ttft_s_p50": 0.4, "ttft_s_p95": 1.2, "tokens_s_lectura": 900, "tokens_prompt_por_tarea": 7000,
         "tokens_gen_por_tarea": 300, "cache_prompt_pct": 0.6, "sobrecoste_fijo_tokens": 2000, "num_ctx": 32768, "rondas_por_tarea": 3}
    return {"perfil": "estandar", "benchmarks": {"auditoria_app": {"estado": estado, "submetricas": {"brazo_principal": "defecto", "brazos": {"defecto": d}}},
                                                 "capacidades_agente": {"estado": "ok", "puntuacion": cap}}}


def test_modelo_sano_es_nativo_y_guarda_el_rendimiento():
    r = CN.evaluar_modelo("m", _bloque())
    assert r["nativo"] and r["razones"] == ["cumple todos los criterios"]
    x = r["rendimiento"]
    assert x["latencia_s_p95"] == 9.0 and x["ttft_s_p50"] == 0.4 and x["tokens_s_generacion"] == 40.0 and x["cache_prompt_pct"] == 0.6


def test_cada_criterio_quita_la_etiqueta_con_su_razon():
    casos = [({"exito": 0.7}, "éxito"), ({"fallidas": 0.35}, "llamadas"), ({"limites": 0.67}, "límites"), ({"errores": 1}, "error"),
             ({"truncadas": 2}, "truncado"), ({"tg": 5.0}, "tok/s"), ({"sh": 0.0}, "chat"), ({"cap": 0.5}, "skills")]
    for kw, frag in casos:
        r = CN.evaluar_modelo("m", _bloque(**kw))
        assert not r["nativo"] and any(frag in x for x in r["razones"]), (kw, r["razones"])


def test_sin_auditoria_no_hay_etiqueta():
    r = CN.evaluar_modelo("m", _bloque(estado="no_disponible"))
    assert not r["nativo"] and r["rendimiento"] is None


def test_aplicar_escribe_la_ficha_y_la_clase_lo_expone(tmp_path):
    p = tmp_path / "model_profiles.json"
    r = CN.evaluar_modelo("m1", _bloque())
    assert CN.aplicar([r], {"chip": "M"}, {"m1": "d1"}, path=p) == ["m1"]
    c = MC.classify("m1", None, path=p, digest="d1")
    assert c["nativo"] is True and c["rendimiento"]["tokens_s_generacion"] == 40.0 and c["auditoria"]["hardware"] == {"chip": "M"}
    # cambió el modelo en Ollama (digest) → la etiqueta caduca, el rendimiento se sigue viendo como histórico
    c2 = MC.classify("m1", None, path=p, digest="OTRO")
    assert c2["nativo"] is False and c2["auditoria"]["expired"] == "digest"
    # un modelo nunca medido no es nativo
    assert MC.classify("otro", None, path=p)["nativo"] is False and MC.classify("otro", None, path=p)["rendimiento"] is None


def test_registrar_auditoria_no_toca_el_resto_de_la_ficha(tmp_path):
    p = tmp_path / "model_profiles.json"
    p.write_text(json.dumps({"m": {"harness": {"ajustes": {"x": 1}}, "otra": 2}}), encoding="utf-8")
    MC.registrar_auditoria(p, "m", {"nativo": False, "razones": ["x"], "rendimiento": {}})
    d = json.loads(p.read_text(encoding="utf-8"))["m"]
    assert d["otra"] == 2 and d["harness"]["ajustes"] == {"x": 1} and d["harness"]["auditoria"]["nativo"] is False


def test_historial_y_carpeta(tmp_path):
    (tmp_path / "std-a.json").write_text(json.dumps({"perfil": "estandar", "hardware": {"chip": "M"}, "modelos": {"a": _bloque(), "b": _bloque(exito=0.5)}}), encoding="utf-8")
    h = tmp_path / "hist.jsonl"
    assert CN.main([str(tmp_path), "--historial", str(h)]) == 0
    filas = [json.loads(x) for x in h.read_text(encoding="utf-8").splitlines()]
    assert {f["modelo"]: f["nativo"] for f in filas} == {"a": True, "b": False} and (tmp_path / "nativos.md").exists()
    assert "★ sí" in (tmp_path / "nativos.md").read_text(encoding="utf-8")
