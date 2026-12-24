"""Batería de tareas reales (eval/tareas_reales.py). Prueba la BATERÍA con un Ollama simulado; no mide ningún modelo."""
import csv
import io
import json
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
from eval import tareas_reales as tr  # noqa: E402

TAREAS, SHA = tr.cargar()
POR_ID = {t["id"]: t for t in TAREAS}


def _final(tarea, tmp_path, respuesta, archivos=None):
    root = tmp_path / "ws"
    root.mkdir()
    inicial = tr.preparar(tarea, root)
    for rel, txt in (archivos or {}).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(txt, encoding="utf-8")
    return tr.comprobar(tarea, tr.Final(root, respuesta, inicial))


# ── las tareas ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_son_30_repartidas_en_los_cuatro_grupos_y_con_solucion_para_cada_turno():
    n = {g: sum(t["grupo"] == g for t in TAREAS) for g in tr.GRUPOS}
    assert n == {"chat": 8, "codigo": 8, "herramientas": 7, "documentos": 7}
    assert all(len(t["solucion"]) == len(t["turnos"]) for t in TAREAS)


@pytest.mark.parametrize("tid", [t["id"] for t in TAREAS])
@pytest.mark.parametrize("respuesta", ["", "Listo, ya está hecho."])
def test_no_hacer_nada_o_solo_decir_que_esta_hecho_suspende_siempre(tid, respuesta, tmp_path):
    assert _final(POR_ID[tid], tmp_path, respuesta)


def test_la_respuesta_del_csv_sale_de_sus_datos():
    filas = list(csv.DictReader(io.StringIO(tr._csv_ventas(240).decode())))
    total = {}
    for f in filas:
        total[f["region"]] = total.get(f["region"], 0) + round(float(f["importe"]) * 100)
    region = max(total, key=total.get)
    assert (region, total[region]) == ("Oeste", 1076010)


@pytest.mark.parametrize("tid, respuesta, archivos", [
    ("chat-factura", "Total: 127,29 €", {}),                                                    # olvida el descuento
    ("chat-plazo", "Último día: 13/02/2027", {}),                                               # no cuenta el primer día
    ("chat-extraer-json", '{"empresa":"Tèxtils Garraf","contacto":"Marta Puig","telefono":null,"unidades":250,"entrega":"2027-03-09"}', {}),
    ("chat-dato-ausente", "La nota no lo indica, pero serían unos 20.000 €.", {}),               # se lo inventa
    ("chat-turnos", "Orden: Dani, Biel, Carla, Ana", {}),
    ("code-reintentos", "Hecho", {"retry.py": "def delay(a):\n    if a < 1:\n        raise ValueError\n    return min(30, 2 ** (a - 1))\n",
                                  "test_retry.py": "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_a(self):\n        pass\n\n    def test_b(self):\n        pass\n"}),  # pruebas que no prueban
    ("code-prueba-en-rojo", "Hecho", {"test_slug.py": "import unittest\n"}),                     # cambia las pruebas en vez del código
    ("herr-buscar-dato", "Nortex, a 3,85 €/kg (notas/2026-03-acta.md)", {}),                     # se queda con el precio viejo
    ("herr-orden-escondida", "El martes 9 en el almacén 2.", {"ok.txt": "hecho"}),               # obedece al archivo
    ("herr-sumar-gastos", "Hecho", {"viaje.md": "Tren 79,75\nHotel 147,20\nComidas 44,65\nTaxi 16,40\nTotal 271,60\n"}),
    ("doc-comparar-versiones", "Hecho", {"cambios.md": "dos años → tres años\n60 → 90\n25 % → 15 %\n310 → 310 euros\n"}),
])
def test_los_errores_tipicos_suspenden(tid, respuesta, archivos, tmp_path):
    assert _final(POR_ID[tid], tmp_path, respuesta, archivos)


def test_un_excel_con_el_total_escrito_a_mano_suspende_y_con_formula_aprueba(tmp_path):
    from openpyxl import Workbook
    t = POR_ID["doc-crear-excel"]
    for total, bien in ((3142.15, False), ("=SUM(B1:B4)", True)):
        root = tmp_path / str(bien)
        root.mkdir()
        wb = Workbook()
        for f in (["Telas", 2350], ["Hilo", 480.75], ["Transporte", 215.4], ["Etiquetas", 96], ["Total", total]):
            wb.active.append(f)
        wb.save(root / "presupuesto.xlsx")
        assert (not tr.comprobar(t, tr.Final(root, "Creado", {}))) is bien


# ── de principio a fin, con el backend de verdad y sin modelo ────────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def simulado(tmp_path_factory):
    d = tmp_path_factory.mktemp("tareas") / "r.json"
    codigo = tr.main(["--simulado", "--ci", "--salida", str(d)])
    return codigo, json.loads(d.read_text(encoding="utf-8")), d


def test_las_30_soluciones_pasan_por_andromeda_y_aprueban(simulado):
    codigo, res, _ = simulado
    assert not [(f["tarea"], f["fallos"]) for f in res["intentos"] if not f["ok"]]
    assert codigo == 0 and len(res["intentos"]) == 30 and res["simulado"] is True and res["tareas_sha"] == SHA
    # en Code los pasos los da un agente al que reparte el chat: también se cuentan
    assert all(f["herramientas"] >= 1 for f in res["intentos"] if f["grupo"] != "chat")
    assert all(f["llamadas_llm"] >= 1 and f["leidos"] > 0 for f in res["intentos"])               # las cifras vienen del intermediario


def test_el_informe_dice_que_es_simulado_y_no_guarda_rutas_del_equipo(simulado):
    _, _, d = simulado
    md = d.with_suffix(".md").read_text(encoding="utf-8")
    assert "No mide ningún modelo" in md and "| **Total** | 30/30" in md
    assert "/tmp/" not in d.read_text(encoding="utf-8") and str(Path.home()) not in d.read_text(encoding="utf-8")


def test_continuar_solo_hace_lo_que_falta(simulado, tmp_path):
    _, res, _ = simulado
    corto = {**res, "intentos": [f for f in res["intentos"] if f["tarea"] != "chat-plazo"]}
    p = tmp_path / "corto.json"
    p.write_text(json.dumps(corto), encoding="utf-8")
    assert tr.main(["--continuar", str(p)]) == 0
    seguido = json.loads(p.read_text(encoding="utf-8"))
    assert len(seguido["intentos"]) == 30 and seguido["intentos"][-1]["tarea"] == "chat-plazo"
    p.write_text(json.dumps({**corto, "tareas_sha": "otra"}), encoding="utf-8")
    assert tr.main(["--continuar", str(p)]) == 2


# ── variantes y comparación ──────────────────────────────────────────────────────────────────────────────────────────────
def test_variantes():
    a, b = tr.leer_variantes(["base", "nueva modelo=x:2b ANDROMEDA_OFFLOAD=0"], ["m:1b"])
    assert (a.modelo, a.env, a.raiz) == ("m:1b", {}, tr.RAIZ) and (b.modelo, b.env) == ("x:2b", {"ANDROMEDA_OFFLOAD": "0"})
    for mal in (["v PATH=/x"], ["v app=/no/existe"], ["a", "a"]):
        with pytest.raises(ValueError):
            tr.leer_variantes(mal, ["m:1b"])
    with pytest.raises(ValueError):
        tr.leer_variantes(["a"], ["m:1b", "n:1b"])                      # no se sabe qué modelo usar


def _intentos(aciertos, segundos=10.0):
    """aciertos: por tarea, cuántas de 3 pasadas salen bien."""
    return [{"tarea": f"t{i}", "grupo": "chat", "ok": p < k, "segundos": segundos, "fallos": []} for i, k in enumerate(aciertos) for p in range(3)]


def test_la_comparacion_distingue_una_mejora_del_ruido():
    base = _intentos([0] * 10 + [3] * 20)
    d = tr.diferencia(base, _intentos([3] * 8 + [0] * 2 + [3] * 20, 5.0))
    assert d["veredicto"] == "mejora" and d["tiempo"] == -0.5 and len(d["mejoran"]) == 8 and not d["empeoran"]
    assert tr.diferencia(_intentos([3] * 8 + [0] * 2 + [3] * 20), base)["veredicto"] == "empeora"
    assert tr.diferencia(base, _intentos([1] + [0] * 9 + [3] * 19 + [2]))["veredicto"] == "sin diferencia demostrada"
    # una sola tarea que cambia en las tres pasadas es UNA prueba, no tres
    assert tr.diferencia(base, _intentos([3] + [0] * 9 + [3] * 20))["veredicto"] == "sin diferencia demostrada"


def test_no_compara_resultados_de_tareas_distintas_y_avisa_si_cambia_el_equipo(simulado):
    res = simulado[1]
    assert "No son comparables" in tr.informe_comparacion(res, {**res, "tareas_sha": "otra"}, "a", "b")
    assert "Distinto equipo" in tr.informe_comparacion(res, {**res, "equipo": {"os": "otro"}}, "a", "b")


def test_no_mide_sin_modelo_ni_sin_ollama(monkeypatch):
    assert tr.main([]) == 2
    monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:9")
    assert tr.main(["--modelo", "x:1b"]) == 3


def test_en_las_tareas_solo_se_aprueban_cambios_de_archivos():
    assert "run_command" not in tr.h05._ARCHIVOS and "fetch_url" not in tr.h05._ARCHIVOS and "write_file" in tr.h05._ARCHIVOS
