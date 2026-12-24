"""Informe de la auditoría completa: las reglas disparan lo que deben con datos sintéticos y el informe se escribe."""
import json

from eval import auditoria_informe as I


def _b(p):
    return {"puntuacion": p}


def _brazo(exito=0.9, fijo=2000, nctx=8192, **kw):
    d = {"n": 15, "exito": _b(exito), "tasa_llamada_fallida": 0.02, "llamadas_totales": 30, "sin_herramientas_no_llama": _b(1.0), "sobrecoste_fijo_tokens": fijo,
         "num_ctx": nctx, "truncadas": 0, "errores_o_timeouts": 0, "aprobaciones_pedidas": 0, "avisos_bucle": {}, "por_categoria": {"limites": _b(1.0)},
         "tokens_s_generacion": 40.0, "fallos": [], "llamadas_por_tarea_con_herramientas": 1.5, "rondas_por_tarea": 2, "tokens_prompt_por_tarea": 5000,
         "tokens_gen_por_tarea": 80, "pared_s_mediana": 9, "tokens_s_lectura": 900}
    d.update(kw)
    return d


def _modelo(brazos, agente=None):
    bs = {"auditoria_app": {"estado": "ok", "submetricas": {"brazos": brazos}}}
    if agente:
        bs["capacidades_agente"] = {"estado": "ok", "submetricas": agente}
    return {"benchmarks": bs}


def _areas(h):
    return {(x["sev"], x["hallazgo"][:25]) for x in h}


def test_modelo_sano_sin_hallazgos_graves():
    h, nom = I.reglas_modelo("m", _modelo({"defecto": _brazo(fijo=1000)}))
    assert not [x for x in h if x["sev"] in ("alta", "media")] and not nom


def test_reglas_de_modelo_disparan():
    br = {"defecto": _brazo(exito=0.4, fijo=3000, nctx=8192, tasa_llamada_fallida=0.3, truncadas=2, errores_o_timeouts=1,
                            sin_herramientas_no_llama=_b(0.5), por_categoria={"limites": _b(0.5)}, avisos_bucle={"warning:claim_retry": 4}),
          "sin_enrutador": _brazo(exito=0.7, fijo=2000), "estructurado": _brazo(exito=0.8)}
    h, _ = I.reglas_modelo("m", _modelo(br, {"parejas_discordantes": {"mejora_con_enrutador": 1, "empeora_con_enrutador": 9},
                                                "sin_enrutador": _b(0.9), "con_enrutador": _b(0.8)}))
    textos = " | ".join(x["hallazgo"] for x in h)
    for frag in ("menos del 60", "fallan", "no las necesitan", "ocupan demasiada ventana", "truncó", "error", "LÍMITES", "corregir al modelo", "añade tokens fijos",
                 "peor que sin él", "estructurado resuelve", "empeora la carga"):
        assert frag in textos, frag
    assert all(x["mejora"] and x["evidencia"] for x in h)


def test_sobrecoste_medio_y_absoluto():
    h, _ = I.reglas_modelo("m", _modelo({"defecto": _brazo(fijo=7000, nctx=65536)}))
    assert any("sobrecoste fijo" in x["hallazgo"] and x["sev"] == "media" for x in h)          # 7000 tokens > umbral absoluto aunque sea el 11 % de la ventana


def test_modelo_sin_auditoria_va_a_no_medido():
    _, nom = I.reglas_modelo("m", {"benchmarks": {"auditoria_app": {"estado": "no_disponible", "motivo": "sin URL"}}})
    assert nom and "sin URL" in nom[0]


def test_diagnostico_reglas():
    d = {"selftest": {"resumen": {"counts": {"fail": 2, "warn": 1, "ok": 10}}}, "resumen": {"selftest": "done", "rutas_5xx": ["/api/x"], "rutas_error": [], "lentas": [["/api/lenta", 900.0], ["/api/ok", 20.0]]},
         "arranque": {"arranque_ms": 12000}, "arranque_en_proceso": {"rss_tras_rutas_mb": 2000}}
    h, _ = I.reglas_diagnostico(d)
    t = " | ".join(x["hallazgo"] for x in h)
    assert "selftest" in t and "5xx" in t and "p95" in t and "arranque" in t and "RAM" in t
    assert I.reglas_diagnostico(None)[1]
    # solo avisos: severidad baja, nunca «alta» (regresión: «done» se marcaba como fallo)
    h2, _ = I.reglas_diagnostico({"selftest": {"resumen": {"counts": {"fail": 0, "warn": 13, "ok": 339}}}, "resumen": {"selftest": "done"}})
    assert [x["sev"] for x in h2 if "selftest" in x["hallazgo"]] == ["baja"]
    assert not I.reglas_diagnostico({"selftest": {"resumen": {"counts": {"fail": 0, "warn": 0, "ok": 5}}}, "resumen": {"selftest": "done"}})[0]


def test_capacidades_reglas():
    def m(top1, ninguna, eq):
        return {"produccion": {"test": {"top1": _b(top1), "precision_ninguna": _b(ninguna), "ruta_equivocada": _b(eq)}}}
    c = {"configuraciones": {"bm25": m(0.79, 0.9, 0.04), "qwen3-embedding": m(0.95, 0.4, 0.2), "qwen3-embedding+cal": m(0.80, 0.85, 0.03) | {"umbrales": {"low": 0.5}}}}
    h, _ = I.reglas_capacidades(c)
    t = " | ".join(x["hallazgo"] for x in h)
    assert "casi nunca se abstiene" in t and "mejora el top-1" in t and "Cuesta recall" in " ".join(x["mejora"] for x in h)
    sin = {"configuraciones": {"bm25": m(0.79, 0.9, 0.04)}}
    assert "solo usa BM25" in " ".join(x["hallazgo"] for x in I.reglas_capacidades(sin)[0])


def test_informe_extremo_a_extremo(tmp_path):
    (tmp_path / "std-m.json").write_text(json.dumps({"modelos": {"m:1b": _modelo({"defecto": _brazo(exito=0.5, fijo=3000)})}}), encoding="utf-8")
    (tmp_path / "diagnostico-1.json").write_text(json.dumps({"resumen": {"selftest": "ok", "rutas": 3, "rutas_2xx": 3, "lentas": []}}), encoding="utf-8")
    (tmp_path / "diagnostico-1-selftest.json").write_text("{}", encoding="utf-8")
    assert I.main([str(tmp_path)]) == 0
    md = (tmp_path / "informe.md").read_text(encoding="utf-8")
    assert "Hallazgos y mejoras" in md and "m:1b" in md and "No se pudo medir" in md and "Límites" in md
    j = json.loads((tmp_path / "informe.json").read_text(encoding="utf-8"))
    assert any(x["sev"] == "alta" for x in j["hallazgos"]) and any("Enrutador" in x for x in j["no_medido"])


def test_p_signo_exacto():
    assert I.p_signo(0, 0) == 1.0
    assert abs(I.p_signo(4, 5) - 1.0) < 1e-9                       # 4 vs 5: ruido
    assert abs(I.p_signo(11, 1) - 0.00635) < 1e-4                  # 11 vs 1 (gemma4 calibrado, auditoría 5-dic): no es azar
    assert I.p_signo(3, 1) > 0.5


def test_ab_no_concluyente_no_es_alta_y_calibrado_significativo_recomienda_aplicar():
    s = {"parejas_discordantes": {"mejora_con_enrutador": 4, "empeora_con_enrutador": 5}, "sin_enrutador": _b(0.75), "con_enrutador": _b(0.85),
         "con_enrutador_calibrado": _b(0.96), "parejas_discordantes_cal": {"mejora": 11, "empeora": 1},
         "carga_espuria_con": _b(0.29), "carga_espuria_cal": _b(0.07)}
    h, _ = I.reglas_modelo("m", _modelo({"defecto": _brazo()}, s))
    por = {x["hallazgo"]: x for x in h}
    no_conc = next(x for k, x in por.items() if "no concluyente" in k)
    assert no_conc["sev"] == "info"
    cal = next(x for k, x in por.items() if "CALIBRADO mejora" in k)
    assert cal["sev"] == "media" and "--aplicar-umbrales" in cal["mejora"]


def test_limite_sin_intentar_es_info_no_alta():
    h, _ = I.reglas_modelo("m", _modelo({"defecto": _brazo(arnes_no_probado=1)}))
    assert any(x["sev"] == "info" and "no se ejercitó" in x["hallazgo"] for x in h)
    assert not any(x["sev"] == "alta" for x in h)
