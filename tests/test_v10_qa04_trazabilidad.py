"""QA-04 (Plan Maestro v10): trazabilidad hallazgo ↔ prueba. Cada entrada apunta a pruebas que existen; las de hallazgos
abiertos o requisitos futuros deben estar en xfail(strict=True); las corregidas, no."""
import json
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
MAPA = json.loads((RAIZ / "tests" / "manifests" / "trazabilidad.json").read_text(encoding="utf-8"))


def _fuente_de(nodeid: str) -> tuple[str, str]:
    archivo, _, nombre = nodeid.partition("::")
    return (RAIZ / archivo).read_text(encoding="utf-8"), nombre.split("[")[0]


def _bloque(fuente: str, nombre: str) -> str:
    m = re.search(rf"((?:@[^\n]*\n(?:[ \t]+[^\n]*\n)*)*)(?:async )?def {re.escape(nombre)}\b", fuente)
    assert m, nombre
    return m.group(1)


def test_cada_hallazgo_apunta_a_pruebas_que_existen():
    for hid, e in MAPA.items():
        if hid.startswith("_"):
            continue
        assert e["pruebas"], hid
        for nodeid in e["pruebas"]:
            fuente, nombre = _fuente_de(nodeid)
            assert re.search(rf"def {re.escape(nombre)}\b", fuente), f"{hid}: {nodeid} no existe"


def test_los_abiertos_estan_en_xfail_estricto_y_los_corregidos_no():
    for hid, e in MAPA.items():
        if hid.startswith("_"):
            continue
        for nodeid in e["pruebas"]:
            fuente, nombre = _fuente_de(nodeid)
            decor = _bloque(fuente, nombre)
            if e["estado"] == "abierto":
                assert "xfail(strict=True" in decor and hid in decor, f"{hid}: {nodeid} debe ser xfail estricto con su ID"
            elif e["estado"] in ("corregido", "verificado"):
                assert "xfail" not in decor, f"{hid}: {nodeid} está corregido y sigue en xfail"


def test_todas_las_tareas_sec_de_la_fase_1_tienen_prueba_nombrada():
    tareas = {e["tarea"].split("/")[0] for k, e in MAPA.items() if not k.startswith("_")}
    for t in ("SEC-01", "SEC-02", "SEC-03", "SEC-04", "SEC-05", "SEC-06", "SEC-07", "SEC-12", "CORE-02", "REL-01"):
        assert t in tareas, t
