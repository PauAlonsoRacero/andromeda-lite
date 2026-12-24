"""QA-01 (Plan Maestro v10): inventario vivo. Fallan si aparece algo sin declarar o si el número de «sin_revisar» sube."""
import copy
import json
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))
import qa_inventory as qa  # noqa: E402

MANIFIESTO = json.loads(qa.MANIFIESTO.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def inventario():
    return qa.actual()


def test_el_manifiesto_coincide_con_el_codigo(inventario):
    assert qa.comparar(inventario, MANIFIESTO) == []


def test_una_ruta_nueva_sin_declarar_hace_fallar_el_inventario(inventario):
    falso = copy.deepcopy(inventario)
    falso["rutas_http"].append("POST /api/ficticia/qa01")
    errores = qa.comparar(falso, MANIFIESTO)
    assert any("/api/ficticia/qa01" in e and "no está declarado" in e for e in errores)


def test_un_websocket_o_componente_nuevo_tambien(inventario):
    for cat, valor in (("websockets", "/api/ficticio/ws"), ("componentes", "frontend/src/components/Ficticio.jsx"),
                       ("ajustes", "andromeda_ficticio"), ("comandos_slash", "/ficticio")):
        falso = copy.deepcopy(inventario)
        falso[cat].append(valor)
        assert any(valor in e for e in qa.comparar(falso, MANIFIESTO)), cat


def test_el_contador_sin_revisar_solo_puede_bajar(inventario):
    man = copy.deepcopy(MANIFIESTO)
    man["techo_sin_revisar"] -= 1                       # alguien intenta... no: el techo baja y el contador real no
    assert any("solo puede bajar" in e for e in qa.comparar(inventario, man))
    nuevo = qa.actualizar(inventario, man, None)
    assert nuevo["techo_sin_revisar"] <= man["techo_sin_revisar"]   # actualizar nunca sube el techo


def test_una_cubierta_debe_apuntar_a_una_prueba_que_existe(inventario):
    man = copy.deepcopy(MANIFIESTO)
    ruta = next(k for k, v in man["rutas_http"].items() if v["estado"] == "cubierta")
    man["rutas_http"][ruta] = {"estado": "cubierta", "prueba": "tests/test_no_existe.py::test_x"}
    assert any("no existe" in e for e in qa.comparar(inventario, man))


def test_verify_detecta_una_cubierta_que_no_se_llamo():
    ruta = next(k for k, v in MANIFIESTO["rutas_http"].items() if v["estado"] == "cubierta")
    assert qa.verificar(MANIFIESTO, {}) and any(ruta in e for e in qa.verificar(MANIFIESTO, {}))
    assert qa.verificar(MANIFIESTO, {k: "x" for k in MANIFIESTO["rutas_http"]}) == []
