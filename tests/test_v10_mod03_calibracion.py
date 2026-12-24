"""MOD-03 · calibración reproducible de los valores por defecto de selección de modelo (scripts/mod03_calibrar.py).

Los modelos de estas pruebas son INVENTADOS (alfa:70b…): el script no debe conocer ninguno. Las mediciones reales que hay en el repositorio
solo se usan en las pruebas de «el archivo versionado coincide con lo que se regenera»."""
import hashlib
import json
import re
import sys
from pathlib import Path

import pytest

from app.models import calibration as cal
from app.models import defaults as d

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import mod03_calibrar as mc  # noqa: E402

CRIT = json.loads(cal.CRITERIA.read_text(encoding="utf-8"))
TABLA = d.load_table()


def _nb(cpu="Chip Falso X", ram=64.0, **extra):
    base = {"fecha": "2026-01-02", "hw": {"cpu": cpu, "ram_gb": ram, "ollama_version": "9.9.9"},
            "instalados": {"alfa:70b": {"gb": 40.0, "embedding": False}, "beta:30b": {"gb": 18.0, "embedding": False},
                           "gamma:7b": {"gb": 4.5, "embedding": False}, "emb:1b": {"gb": 0.6, "embedding": True}},
            "velocidad": {"alfa:70b": {"tok_s": 12.0}, "beta:30b": {"tok_s": 31.0}, "gamma:7b": {"tok_s": 90.0}, "emb:1b": {"tok_s": 500.0}},
            "prefijo": {"alfa:70b": {"pe_ms": [9000, 100]}, "beta:30b": {"pe_ms": [5000, 200]}, "gamma:7b": {"pe_ms": [800, 790]}},
            "tools": {"alfa:70b": {"nativo": {"acierto": "6/6"}}, "beta:30b": {"nativo": {"acierto": "sin tools"}, "estructurado": {"acierto": "6/6"}},
                      "gamma:7b": {"nativo": {"acierto": "6/6"}}}}
    base.update(extra)
    return base


def _dir(tmp_path, **ficheros):
    for n, c in ficheros.items():
        (tmp_path / n).write_text(json.dumps(c), encoding="utf-8")
    return tmp_path


def _calib(tmp_path, nb=None, crit=None, **otros):
    _dir(tmp_path, **{"m.json": nb or _nb(), **otros})
    return mc.calibrar(mc.descubrir([tmp_path]), crit or CRIT, TABLA)


# ── descubrimiento por contenido ─────────────────────────────────────────────────────────────────────────────────────────
def test_descubre_por_contenido_y_ignora_lo_que_no_es_medicion(tmp_path):
    _dir(tmp_path, **{"cualquier_nombre.json": _nb(), "bench.json": {"source": "real", "hardware": {"cpu": "x", "ram_gb": 8}, "results": []},
                      "vivo.json": {"modelo": "m:1b", "resumen": {}}, "kv.json": {"modelo": "m:1b", "resultados": {"estable": {}}},
                      "sim.json": {"source": "simulated", "hardware": {}, "results": []}, "otro.json": {"a": 1}, "lista.json": [1, 2]})
    (tmp_path / "roto.json").write_text("{no es json", encoding="utf-8")
    tipos = {f["archivo"]: f["tipo"] for f in mc.descubrir([tmp_path])}
    assert tipos == {"bench.json": "inference_bench", "cualquier_nombre.json": "mediciones", "kv.json": "kvcache", "vivo.json": "tools_vivo"}   # la simulación no cuenta


# ── criterios ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_veredictos_por_perfil_y_modelos_de_embeddings_excluidos(tmp_path):
    c = _calib(tmp_path)
    m = c["machines"][0]["models"]
    assert "emb:1b" not in m
    assert m["alfa:70b"]["veredictos"]["chat"]["falla"] == ["tok_s"]                          # 12 tok/s < mínimo
    assert m["beta:30b"]["veredictos"]["chat"]["cumple"] and m["beta:30b"]["veredictos"]["agente"]["cumple"]
    assert m["gamma:7b"]["veredictos"]["agente"]["falla"] == ["prefix_reuse"]                 # 790/800 ms: no reutiliza


def test_herramientas_usa_nativo_y_si_no_el_estructurado(tmp_path):
    m = _calib(tmp_path)["machines"][0]["models"]
    assert (m["alfa:70b"]["metricas"]["tool_via"], m["beta:30b"]["metricas"]["tool_via"]) == ("nativo", "estructurado")
    assert m["beta:30b"]["metricas"]["tool_k"] == 6 and m["beta:30b"]["metricas"]["tool_n"] == 6


def test_acierto_de_herramientas_bajo_el_umbral_o_con_pocas_pruebas_no_cumple(tmp_path):
    nb = _nb()
    nb["tools"]["beta:30b"] = {"nativo": {"acierto": "sin tools"}, "estructurado": {"acierto": "5/6"}}     # 0,83 < 0,85
    nb["tools"]["gamma:7b"] = {"nativo": {"acierto": "3/3"}}                                              # 3 pruebas < mínimo: indeterminado, no «aprobado»
    m = _calib(tmp_path, nb)["machines"][0]["models"]
    assert m["beta:30b"]["veredictos"]["agente"]["falla"] == ["tool_success"]
    assert "tool_success" in m["gamma:7b"]["veredictos"]["agente"]["indeterminado"]


def test_dato_que_falta_es_indeterminado_y_no_se_recomienda(tmp_path):
    nb = _nb()
    del nb["tools"]["gamma:7b"], nb["prefijo"]["beta:30b"]
    c = _calib(tmp_path, nb)["machines"][0]
    assert c["models"]["beta:30b"]["veredictos"]["agente"]["indeterminado"] == ["prefix_reuse"]
    assert c["models"]["beta:30b"]["veredictos"]["chat"]["cumple"]                            # para chat solo se exige velocidad
    assert c["recommended"]["agente"] is None                                                  # beta sin prefijo, gamma sin herramientas, alfa lento
    assert c["recommended"]["chat"]["model"] == "beta:30b"


def test_ranking_por_tamano_medido_y_desempate_por_velocidad(tmp_path):
    c = _calib(tmp_path)["machines"][0]
    assert c["recommended"]["chat"]["model"] == "beta:30b" and c["recommended"]["chat"]["ordenado_por"] == "size_gb medido"   # 18 GB > 4,5 GB
    assert c["recommended"]["chat"]["alternativas"] == ["gamma:7b"]
    nb = _nb()
    nb["instalados"] = {}                                                                      # sin tamaños: parámetros de la etiqueta
    r = _calib(tmp_path, nb)["machines"][0]["recommended"]["chat"]
    assert r["model"] == "beta:30b" and "etiqueta" in r["ordenado_por"]


def test_los_umbrales_salen_del_archivo_de_criterios_no_del_codigo(tmp_path):
    estricta = json.loads(json.dumps(CRIT))
    estricta["umbrales"]["tok_s_min"] = 100.0
    assert _calib(tmp_path, crit=estricta)["machines"][0]["recommended"]["chat"] is None
    laxa = json.loads(json.dumps(CRIT))
    laxa["umbrales"]["tok_s_min"] = 5.0
    assert _calib(tmp_path, crit=laxa)["machines"][0]["recommended"]["chat"]["model"] == "alfa:70b"     # ahora el de 70B (40 GB) pasa y es el mayor


def test_prefijo_por_ahorro_de_tiempo_de_kvcache(tmp_path):
    nb = _nb()
    nb["prefijo"] = {}
    kv = {"modelo": "gamma:7b", "resultados": {"estable": {"ahorro_tiempo": 0.7}, "_senal_valida": True}}
    c = _calib(tmp_path, nb, **{"kv.json": kv})["machines"][0]["models"]["gamma:7b"]
    assert c["veredictos"]["agente"]["criterios"]["prefix_reuse"] is True and c["metricas_sin_equipo_declarado"] == ["prefix_saving"]
    kv["resultados"]["_senal_valida"] = False                                                  # señal no válida: se ignora
    assert _calib(tmp_path, nb, **{"kv.json": kv})["machines"][0]["models"]["gamma:7b"]["veredictos"]["agente"]["criterios"]["prefix_reuse"] is None


def test_resultados_sin_equipo_se_suman_y_se_marcan_como_prestados(tmp_path):
    v1 = {"modelo": "gamma:7b", "resumen": {"A": {"exito_por_intento": {"n": 6, "k": 6}}, "C": {"exito_por_intento": {"n": 6, "k": 5}}}}
    v2 = {"modelo": "gamma:7b", "resumen": {"A": {"exito_por_intento": {"n": 6, "k": 6}}}}
    nb = _nb()
    del nb["tools"]["gamma:7b"]
    m = _calib(tmp_path, nb, **{"v1.json": v1, "v2.json": v2})["machines"][0]["models"]["gamma:7b"]
    assert (m["metricas"]["tool_k"], m["metricas"]["tool_n"]) == (17, 18) and "tool_k" in m["metricas_sin_equipo_declarado"]


def test_cada_equipo_solo_ve_lo_medido_en_el_suyo(tmp_path):
    otro = _nb(cpu="Otro Chip", ram=16.0, velocidad={"delta:3b": {"tok_s": 50.0}}, prefijo={}, tools={}, instalados={})
    c = _calib(tmp_path, **{"otro.json": otro})
    claves = {m["machine"]["key"]: m for m in c["machines"]}
    assert set(claves) == {cal.hw_key("Chip Falso X", 64), cal.hw_key("Otro Chip", 16)}
    assert set(claves[cal.hw_key("Otro Chip", 16)]["models"]) == {"delta:3b"}
    assert "delta:3b" not in claves[cal.hw_key("Chip Falso X", 64)]["models"]


def test_presupuesto_prioriza_medido_sobre_declarado_sobre_estimado(tmp_path):
    def bud(**hw):
        nb = _nb()
        nb["hw"].update(hw)
        return mc.presupuesto(mc.equipo_de({"tipo": "mediciones", "datos": nb}))
    assert bud(wired_limit_mb="30720", gpu_budget_gb=10)[0] == 30.0 and "medido" in bud(wired_limit_mb="30720")[1]
    assert bud(wired_limit_mb="0", gpu_budget_gb=10)[0] == 10.0
    b, origen = bud(wired_limit_mb="")
    assert "SUPOSICIÓN" in origen or b is None                                                  # sin datos: se dice que es una suposición


def test_franja_de_la_tabla_se_lee_de_config_y_el_resto_queda_como_hipotesis(tmp_path):
    nb = _nb()
    nb["hw"]["gpu_budget_gb"] = 25.0
    c = _calib(tmp_path, nb)
    fila = next(r for r in TABLA["rows"] if r["min_gb"] <= 25.0 < r["max_gb"])
    assert c["machines"][0]["fila_de_tabla"] == {"min_gb": fila["min_gb"], "max_gb": fila["max_gb"]}
    hip = " ".join(c["hypotheses"])
    assert all(f"[{r['min_gb']}, {r['max_gb']})" in hip for r in TABLA["rows"] if r is not fila)
    assert f"[{fila['min_gb']}, {fila['max_gb']})" not in hip and "umbrales" in hip and "hypothesis" in hip


def test_salida_determinista(tmp_path):
    a = json.dumps(_calib(tmp_path), sort_keys=True)
    b = json.dumps(_calib(tmp_path), sort_keys=True)
    assert a == b


# ── sin modelos ni memoria escritos en el código ─────────────────────────────────────────────────────────────────────────
def test_el_codigo_no_conoce_ningun_modelo_ni_cifra_de_memoria():
    familias = re.compile(r"\b(qwen|gemma|llama|phi[0-9]|mistral|gpt-oss|deepseek|granite|nomic|bge|olmo|smollm|nemotron)", re.I)
    for f in (ROOT / "scripts" / "mod03_calibrar.py", ROOT / "backend" / "app" / "models" / "calibration.py"):
        txt = f.read_text(encoding="utf-8")
        assert not familias.search(txt), (f.name, familias.search(txt).group(0))
        assert not re.search(r"\b\d+\s*(GB|GiB)\b", re.sub(r'""".*?"""', "", txt, flags=re.S)), f.name       # ni «16 GB» en el código (el docstring explica, no decide)
    assert not familias.search(cal.CRITERIA.read_text(encoding="utf-8"))


# ── hw_key y pick_default ────────────────────────────────────────────────────────────────────────────────────────────────
def test_hw_key_es_estable_ante_formato_y_redondeo_y_distingue_equipos():
    assert cal.hw_key("Apple M4 Max", 48.0) == cal.hw_key("  apple  M4   MAX ", 47.9)
    assert cal.hw_key("Intel(R) Core(TM) i7-9750H CPU @ 2.60GHz", 16) == cal.hw_key("intel core i7-9750h cpu", 16.2)
    assert cal.hw_key("Apple M4 Max", 48) != cal.hw_key("Apple M4 Max", 36) != cal.hw_key("Apple M4 Pro", 48)


def test_pick_default_usa_la_calibracion_solo_en_el_equipo_medido(tmp_path):
    c = _calib(tmp_path)
    clave = cal.hw_key("Chip Falso X", 64)
    tabla = d.pick_default(25)
    otro = d.pick_default(25, machine_key=cal.hw_key("Otro", 8), calibrated=c)
    sin = d.pick_default(25, calibrated=c)
    assert otro["model"] == sin["model"] == tabla["model"] and otro["source"] == tabla["source"]        # otro equipo / sin huella: la tabla, sin generalizar
    r = d.pick_default(25, machine_key=clave, calibrated=c)
    assert r["model"] == "beta:30b" and r["source"] == "calibrated" and r["verified"] is True and "ESTE equipo" in r["note"]
    assert r["license_checked"] is False and r["license_warning"]                                       # la licencia de la fila NO es la de este modelo
    assert d.pick_default(25, machine_key=clave, profile="chat", calibrated=c)["model"] == "beta:30b"
    assert d.pick_default(25, machine_key=clave, installed={"beta:30b": 18.0}, calibrated=c)["download_gb"] == 0.0


def test_pick_default_sin_archivo_calibrado_no_cambia_nada():
    assert d.pick_default(25, machine_key="nadie", calibrated={}) == d.pick_default(25)


# ── CLI ──────────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_cli_desde_medicion_usa_solo_ese_archivo_y_escribe_donde_se_pide(tmp_path, capsys):
    repo = tmp_path / "res"
    repo.mkdir()
    (repo / "vieja.json").write_text(json.dumps(_nb(cpu="Equipo Viejo", ram=8.0)), encoding="utf-8")
    mia = tmp_path / "mia.json"
    mia.write_text(json.dumps(_nb()), encoding="utf-8")
    salida = tmp_path / "out" / "cal.json"
    salida.parent.mkdir()
    assert mc.main(["--desde-medicion", str(mia), "--results-dir", str(repo), "--salida", str(salida), "--escribir"]) == 0
    c = json.loads(salida.read_text(encoding="utf-8"))
    assert [m["machine"]["cpu"] for m in c["machines"]] == ["Chip Falso X"] and [f["archivo"] for f in c["fuentes"]] == ["mia.json"]
    capsys.readouterr()
    assert mc.main(["--desde-medicion", str(mia), "--results-dir", str(repo), "--con-repo", "--salida", str(salida), "--json"]) == 0
    out = capsys.readouterr().out
    c2 = json.loads(out[out.index("{"):])
    assert {m["machine"]["cpu"] for m in c2["machines"]} == {"Chip Falso X", "Equipo Viejo"}              # --con-repo SÍ mezcla (cada equipo por separado)


def test_cli_rechaza_un_json_que_no_es_una_medicion_y_no_escribe(tmp_path):
    malo = tmp_path / "malo.json"
    malo.write_text('{"a": 1}', encoding="utf-8")
    salida = tmp_path / "cal.json"
    assert mc.main(["--desde-medicion", str(malo), "--salida", str(salida), "--escribir"]) == 2 and not salida.exists()


def test_cli_por_defecto_solo_propone_no_escribe(tmp_path, capsys):
    res = tmp_path / "r"
    res.mkdir()
    (res / "m.json").write_text(json.dumps(_nb()), encoding="utf-8")
    salida = tmp_path / "cal.json"
    assert mc.main(["--results-dir", str(res), "--salida", str(salida)]) == 0
    assert not salida.exists() and "Recomendado" in capsys.readouterr().out


# ── lo versionado en el repositorio ──────────────────────────────────────────────────────────────────────────────────────
def test_el_archivo_calibrado_versionado_es_lo_que_se_regenera_de_eval_results():
    """Si cambias `eval/results/` o `config/mod03_criterios.json`, regenera con `python scripts/mod03_calibrar.py --escribir`."""
    c = mc.calibrar(mc.descubrir([mc.RESULTS]), CRIT, TABLA)
    assert json.loads(cal.CALIBRATED.read_text(encoding="utf-8")) == json.loads(json.dumps(c, sort_keys=True))


def test_lo_que_espera_a_repetirse_no_cuenta_salvo_si_se_pide(tmp_path, monkeypatch):
    _dir(tmp_path, **{"a.json": _nb(), "b.json": _nb(cpu="Otro Chip")})
    espera = tmp_path / "espera" / "e.json"
    espera.parent.mkdir()
    espera.write_text(json.dumps({"archivos": {"b.json": "repetir"}}), encoding="utf-8")
    monkeypatch.setattr(mc, "EN_ESPERA", espera)
    assert [f["archivo"] for f in mc.descubrir([tmp_path])] == ["a.json"]
    assert [f["archivo"] for f in mc.descubrir([tmp_path / "b.json"])] == ["b.json"]


def test_lo_que_esta_en_espera_existe_y_tiene_motivo():
    esperan = json.loads(mc.EN_ESPERA.read_text(encoding="utf-8"))["archivos"]
    assert all((mc.RESULTS / f).is_file() and motivo for f, motivo in esperan.items())


def test_cada_fuente_citada_existe_y_no_ha_cambiado():
    for f in cal.load()["fuentes"]:
        assert hashlib.sha256((mc.RESULTS / f["archivo"]).read_bytes()).hexdigest()[:16] == f["sha256"], f["archivo"]


def test_lo_versionado_distingue_transcrito_de_medido_y_no_marca_nada_de_inferencia_como_medido():
    from app.core import inference_evidence as ev
    t = json.loads((mc.RESULTS / "mediciones-07nov-transcritas.json").read_text(encoding="utf-8"))
    assert t["fuente"] == "transcrito" and "TRANSCRITO" in t["nota"]
    medidos = [e for e in ev.load()["defaults"] if e["status"] == "measured"]
    # 30-nov: ctx>=32GB pasó a «measured» con un inference-live REAL del M4 Max. Lo transcrito nunca cuenta como medición.
    assert all(e["result_file"].startswith("inference-live-") for e in medidos)
    assert not [e for e in medidos if "transcrit" in e["result_file"]]
    assert ev.problems() == []


def test_hardware_del_banco_de_inferencia_anade_cpu_sin_cambiar_hw_id():
    from eval import inference_bench as ib
    h = ib.hardware()
    clave = json.dumps({k: h.get(k) for k in ("os", "machine", "cpu_count", "ram_gb", "acceleration", "vram_gb", "gpu")}, sort_keys=True, default=str)
    assert h["hw_id"] == hashlib.sha256(clave.encode()).hexdigest()[:12] and "cpu" in h
