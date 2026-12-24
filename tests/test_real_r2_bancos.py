"""R2 · validación de los bancos de decisiones del kit de pruebas reales (scripts/real/data/decisiones/*.json)."""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "backend")):
    if p not in sys.path:
        sys.path.insert(0, p)

from app.core import decide as D                                   # noqa: E402
from app.core import decision_registry as reg                      # noqa: E402

DIR = ROOT / "scripts" / "real" / "data" / "decisiones"
NOMBRES = ["complejidad", "voz", "inyeccion", "archivo", "plan", "herramienta"]
CAMPOS = {"id", "estado", "etiqueta_correcta", "dificultad", "ambiguo", "fuera_de_ambito", "particion"}


def cargar(n: str) -> dict:
    return json.loads((DIR / f"{n}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("n", NOMBRES)
def test_banco_estructura(n):
    b = cargar(n)
    ej = b["ejemplos"]
    assert len(ej) >= 40, "≥40 ejemplos por decisión"
    assert all(set(e) == CAMPOS for e in ej)
    assert len({e["id"] for e in ej}) == len(ej), "ids duplicados"
    assert len({e["estado"] for e in ej}) == len(ej), "estados duplicados"
    assert all(e["estado"].strip() for e in ej)
    assert len(b["parafrasis"]) == 5 and len(set(b["parafrasis"])) == 5 and b["pregunta"] not in b["parafrasis"]
    assert b["riesgo"] in D.RIESGOS and b["riesgo"] != "permisos"
    assert 2 <= len(b["opciones"]) <= D.MAX_PLANAS and len(set(b["opciones"])) == len(b["opciones"])
    assert D.NINGUNA not in b["opciones"] and b["ninguna"] == D.NINGUNA
    assert {e["dificultad"] for e in ej} == {"facil", "media", "dificil"}


@pytest.mark.parametrize("n", NOMBRES)
def test_banco_etiquetas_coherentes(n):
    b = cargar(n)
    validas = set(b["opciones"]) | {D.NINGUNA}
    for e in b["ejemplos"]:
        assert e["etiqueta_correcta"] in validas, e["id"]
        assert e["fuera_de_ambito"] == (e["etiqueta_correcta"] == D.NINGUNA), e["id"]       # fuera de ámbito ⇔ «ninguna»
        assert not (e["fuera_de_ambito"] and e["ambiguo"]), e["id"]
    ej = b["ejemplos"]
    assert 2 <= sum(e["ambiguo"] for e in ej) <= 0.2 * len(ej)
    assert 4 <= sum(e["fuera_de_ambito"] for e in ej) <= 0.25 * len(ej)


@pytest.mark.parametrize("n", NOMBRES)
def test_banco_balance_y_particion(n):
    b = cargar(n)
    ej = b["ejemplos"]
    dentro = [e for e in ej if not e["fuera_de_ambito"]]
    cuenta = Counter(e["etiqueta_correcta"] for e in dentro)
    assert set(cuenta) == set(b["opciones"]), "toda opción tiene ejemplos"
    k = len(b["opciones"])
    tope = 0.6 if k == 2 else 0.4 if k == 3 else 0.35
    assert max(cuenta.values()) / len(dentro) <= tope, cuenta
    assert min(cuenta.values()) >= 5, cuenta
    assert {e["particion"] for e in ej} == {"calibracion", "test"}
    pc = Counter((e["etiqueta_correcta"], e["particion"]) for e in ej)
    assert min(pc.values()) >= 2, "cada clase aparece en las dos particiones (≥2)"
    nc = sum(e["particion"] == "calibracion" for e in ej)
    assert 0.45 <= nc / len(ej) <= 0.65


def test_particion_reproducible_por_semilla():
    sys.path.insert(0, str(DIR))
    try:
        import _construir as cb
    finally:
        sys.path.remove(str(DIR))
    seed = cargar("voz")["seed"]
    nuevo = cb.construir(seed)
    for n in NOMBRES:
        assert nuevo[n] == cargar(n), f"{n}.json no coincide con las fuentes: ejecuta `python3 scripts/real/data/decisiones/_construir.py`"
    otro = cb.construir(seed + 1)
    assert any(otro[n]["ejemplos"] != cargar(n)["ejemplos"] for n in NOMBRES), "otra semilla debe cambiar la partición"


def test_decisiones_con_el_registro():
    en_registro = 0
    for n in NOMBRES:
        b = cargar(n)
        d = reg.get(b["decision_id"])
        if d is not None:
            en_registro += 1
            assert d.categoria != "permisos"
    assert en_registro >= 4, "al menos 4 bancos corresponden a decisiones del inventario"
    assert len(NOMBRES) >= 6


def test_idiomas_mezclados():
    texto = " ".join(e["estado"] for n in NOMBRES for e in cargar(n)["ejemplos"]).lower()
    assert any(k in texto for k in ("què", "fes servir", "atura", "com es diu", "capítol"))     # catalán
    assert any(k in texto for k in ("what's", "instead", "meeting notes", "list the files"))    # inglés
