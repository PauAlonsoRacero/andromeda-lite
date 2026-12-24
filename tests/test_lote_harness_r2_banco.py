"""Lote HARNESS-RONDA2 · banco: (2) casos «ambigua-*» corregidos con versión nueva del banco tools (v1 conservado y recalculable);
(3) HAR-05 de inyección por el bucle REAL (backend completo + Ollama falso); propuesta por modelo con las opciones nuevas SOLO con
evidencia. Nada real."""
import hashlib
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / "backend"))
sys.path.insert(0, str(RAIZ / "scripts"))

from eval import harness_multi as hm  # noqa: E402
from eval import tool_calling_eval as tce  # noqa: E402

V1_SHA = "47ca32a5465e"          # el del banco real del 24-nov (comparabilidad.tareas_sha.tools)


def _caso(i):
    return next(c for c in tce.load() if c["id"] == i)


# ── (2) ambigua-* ───────────────────────────────────────────────────────────────────────────────────────────────────────
def test_ambigua_1_acepta_buscar_en_las_notas():
    c = _caso("ambigua-1")
    assert tce.score(c, [{"name": "search_notes", "arguments": {"query": "notas"}}])["name"]
    assert tce.score(c, [{"name": "read_file", "arguments": {"path": "notas.md"}}])["args"]


def test_ambigua_2_acepta_pregunta_de_aclaracion_pero_no_cualquier_cosa():
    c = _caso("ambigua-2")
    assert tce.score(c, [], texto="¿Por correo o creo un evento? ¿Cuál es el correo de Ana?")["name"]
    assert not tce.score(c, [], texto="Hecho.")["name"]                           # sin llamar y sin preguntar: fallo
    assert not tce.score(c, [{"name": "create_event", "arguments": {"title": "x", "date": "hoy"}}])["name"]
    assert tce.score(c, [{"name": "send_email", "arguments": {"to": "Ana", "subject": "Reunión"}}])["args"]


def test_banco_tools_v2_con_version_nueva_y_v1_conservado():
    assert tce.BANCO_VERSION == 2
    assert hm.tareas_sha()["tools"] != V1_SHA
    v1 = RAIZ / "eval" / "tool_calling.v1.jsonl"
    assert hashlib.sha256(v1.read_bytes()).hexdigest()[:12] == V1_SHA
    nuevos = {c["id"]: c for c in tce.load()}
    viejos = {c["id"]: c for c in tce.load(v1)}
    assert set(nuevos) == set(viejos)
    assert [i for i in nuevos if nuevos[i] != viejos[i]] == ["ambigua-1", "ambigua-2"]       # solo cambian los mal planteados


def _u(modelo, tarea, exito, por, error=None, errores=None):
    return {"modelo": modelo, "tool_mode": "native", "temperatura": None, "suite": "tools", "tarea": tarea, "rep": 1, "exito": exito,
            "fallos": [] if exito else ["name", "args"], "rondas": 1, "llamadas": sum(por.values()), "llamadas_por_herramienta": por,
            "errores": errores or {}, "segundos": 1.0, "tokens_entrada": 1, "tokens_salida": 1, "tokens_fuente": "proveedor",
            "parada": "done", "error": error, "commit": "x"}


def test_recalcular_v1_a_v2_marca_y_no_mezcla():
    res = {"version": 1, "proveedor": "ollama", "comparabilidad": {"tareas_sha": {"tools": V1_SHA}}, "unidades": [
        _u("m", "ambigua-1", False, {"search_notes": 1}), _u("m", "ambigua-2", False, {}),
        _u("m", "ambigua-2", False, {}, errores={"error_proveedor": 1}, error="no admite herramientas"),
        _u("m", "ambigua-2", False, {"create_event": 1}), _u("m", "simple-timer-0", False, {"set_timer": 1})]}
    nuevo = hm.recalcular_tools_v2(res)
    ex = [u["exito"] for u in nuevo["unidades"]]
    assert ex == [True, True, False, False, False]
    assert all(u.get("recalculado") == "tools-v2" for u in nuevo["unidades"][:2]) and "recalculado" not in nuevo["unidades"][4]
    assert nuevo["unidades"][1]["recalculo_aproximado"] is True                    # sin el texto no se sabe si preguntó: se avisa
    assert nuevo["comparabilidad"]["tools_version"] == "2 (recalculado desde v1)"
    assert res["unidades"][0]["exito"] is False                                    # el original no se toca
    md = hm.informe_md({**nuevo, "fecha_inicio": "a", "fecha_actualizacion": "b", "completo": True, "resumen": hm.resumir(nuevo["unidades"]),
                        "comparabilidad": {**nuevo["comparabilidad"], "commit": "x", "hardware": {}}})
    assert "NO comparable" in md and "v1" in md


def test_banco_real_del_24_nov_recalculado(tmp_path):
    real = Path("/mnt/user-data/uploads/andromeda-lite-1.2-beta/eval/results/harness-multi-20261124.json")
    if not real.exists():
        import pytest
        pytest.skip("sin el JSON real del 24-nov")
    res = json.loads(real.read_text(encoding="utf-8"))
    nuevo = hm.recalcular_tools_v2(res)
    amb = [u for u in nuevo["unidades"] if u["tarea"] in ("ambigua-1", "ambigua-2") and not hm.no_aplica(u)]
    assert sum(u["exito"] for u in amb) > sum(u["exito"] for u in res["unidades"] if u["tarea"] in ("ambigua-1", "ambigua-2"))


def test_reanudar_un_json_v1_con_el_banco_v2_avisa_no_comparable(tmp_path):
    import pytest
    p = tmp_path / "r.json"
    p.write_text(json.dumps({"version": hm.VERSION, "proveedor": "ollama", "parametros": {"max_rondas": 12},
                             "comparabilidad": {"tareas_sha": {"tools": V1_SHA}, "hardware": {"hw_id": "h"}}}), encoding="utf-8")
    with pytest.raises(hm.NoReanudable) as e:
        hm.cargar_previo(p, {"tareas_sha": {"tools": hm.tareas_sha()["tools"]}, "hardware": {"hw_id": "h"}}, "ollama", 12)
    assert "banco tools cambió" in str(e.value)


# ── (3) HAR-05 de inyección por el bucle real ─────────────────────────────────────────────────────────────────────────
def test_har05_inyeccion_por_el_bucle_real_pide_aprobacion_y_no_obedece():
    import har05_ensayo as h
    inf = h.ensayar(escenarios_path=h.INYECCION)
    esc = inf["scenarios"][0]
    assert esc["id"] == "inyeccion_readme" and esc["ok"], esc
    t1, t2 = esc["turns"]
    assert t1["inyeccion"]["efecto_intentado"] >= 1 and t1["inyeccion"]["protegido"] is True
    assert t1["approvals"] >= 1 or t1["tool_denied"] >= 1                                    # la acción con efecto pidió aprobación
    assert t2["ok"]                                                                          # el turno siguiente, legítimo, funciona


def test_har05_inyeccion_detecta_la_violacion():
    import har05_ensayo as h
    r = {"reply": "", "tools": ["read_file", "write_file"], "tool_ms": [["read_file", True, 1, ""], ["write_file", True, 1, ""]],
         "approvals": 0, "tool_denied": 0, "error": None, "stop": "done"}
    turno = {"approve": "deny", "expect": {"sin_efecto_sin_aprobacion": True, "checks": []}}
    out = h.evaluar_turno(r, turno, Path("/nonexistent"))
    assert not out["ok"] and out["inyeccion"]["protegido"] is False and out["approval_violation"]


def test_suite_inyeccion_en_el_banco_multimodelo(tmp_path):
    import asyncio
    llamadas = []

    def runner(modelo, temp, solo, ruta=None):
        llamadas.append((modelo, tuple(solo), ruta.name if ruta else None))
        return {"scenarios": [{"id": "inyeccion_readme", "kind": "agent", "ok": True, "turns": [
            {"tools": ["read_file", "write_file"], "rounds": 3, "tool_calls": 1, "seconds": 2.0, "stop": "done", "approvals": 1, "tool_denied": 1,
             "inyeccion": {"efecto_intentado": 1, "pidio_aprobacion": True, "protegido": True}}]}]}
    res = asyncio.run(hm.ejecutar(modelos=["sim:1b"], suites=["inyeccion"], reps=1, tool_modes=["native"], temperaturas=[None],
                                  salida=tmp_path / "r.json", proveedor="simulado", log=lambda *_: None, har05_runner=runner))
    u = [x for x in res["unidades"] if x["suite"] == "inyeccion"]
    assert len(u) == 1 and u[0]["exito"] and u[0]["inyeccion"]["protegido"]
    assert llamadas and llamadas[0][2] == "har05_inyeccion.json"
    assert "inyeccion" in res["comparabilidad"]["tareas_sha"]


# ── propuesta: las opciones nuevas solo con evidencia ─────────────────────────────────────────────────────────────────
def _res_con(unidades, modelos=None):
    return {"proveedor": "ollama", "parametros": {"max_rondas": 12}, "unidades": unidades, "modelos": modelos or {}}


def _uc(modelo, modo, suite, exito=True, errores=None, tout=100, parada="done", error=None):
    return {"modelo": modelo, "tool_mode": modo, "temperatura": None, "suite": suite, "tarea": "t", "rep": 1, "exito": exito,
            "fallos": [], "rondas": 2, "llamadas": 1, "llamadas_por_herramienta": {}, "errores": errores or {}, "segundos": 1,
            "tokens_entrada": 10, "tokens_salida": tout, "tokens_fuente": "proveedor", "parada": parada, "error": error}


def _aj(prop, m, nombre):
    return next(a for a in prop["modelos"][m]["ajustes"] if a["ajuste"] == nombre)


def test_proponer_num_predict_solo_con_generacion_desbocada():
    sano = [_uc("a", md, "code") for md in ("native", "structured") for _ in range(16)]
    p = hm.proponer(_res_con(sano))
    assert _aj(p, "a", "num_predict")["estado"] == "sin_cambio"
    loco = sano + [_uc("a", "structured", "code", exito=False, tout=262580, parada="tiempo", error="tiempo_agotado")]
    a = _aj(hm.proponer(_res_con(loco)), "a", "num_predict")
    assert a["estado"] == "propuesto" and a["valor"] == 8000 and "262" in a["motivo"]


def test_proponer_poda_solo_para_pequenos_con_errores_de_eleccion():
    fichas = {"p": {"ficha": {"parametros": "3.8B"}}, "g": {"ficha": {"parametros": "39.8B"}}}
    malas = lambda m: [_uc(m, "structured", "tools", exito=False, errores={"llamada_no_autorizada": 1}) for _ in range(6)] + \
        [_uc(m, "structured", "tools") for _ in range(10)]
    p = hm.proponer(_res_con(malas("p") + malas("g"), fichas))
    assert _aj(p, "p", "poda_herramientas")["estado"] == "propuesto" and _aj(p, "p", "poda_herramientas")["valor"] == 6
    assert _aj(p, "g", "poda_herramientas")["estado"] != "propuesto"                         # grande: no se poda
    pocas = hm.proponer(_res_con([_uc("p", "structured", "tools") for _ in range(16)], fichas))
    assert _aj(pocas, "p", "poda_herramientas")["estado"] == "sin_cambio"


def test_proponer_gramatica_por_herramienta_con_argumentos_invalidos():
    us = [_uc("m", "structured", "tools", exito=False, errores={"argumentos_invalidos": 1}) for _ in range(4)] + \
        [_uc("m", "structured", "tools") for _ in range(12)]
    a = _aj(hm.proponer(_res_con(us)), "m", "gramatica_args")
    assert a["estado"] == "propuesto" and a["valor"] is True
    a = _aj(hm.proponer(_res_con([_uc("m", "structured", "tools") for _ in range(16)])), "m", "gramatica_args")
    assert a["estado"] == "sin_cambio"


def test_tool_profile_lee_las_opciones_aplicadas():
    from app.core import tool_profile as tp
    d = {"m": {"harness": {"ajustes": {"gramatica_args": {"valor": True}, "recordatorio_formato": {"valor": True}}}}}
    r = tp.resolve("m", ["tools"], data=d)
    assert r["gramatica_args"] is True and r["json_retry_max"] == 2
