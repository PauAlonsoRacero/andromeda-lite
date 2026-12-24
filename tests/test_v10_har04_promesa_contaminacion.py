"""HAR-04: (1) medida de la heurística «promete y no hace» con umbrales justificados; (2) tras leer contenido externo, toda acción con
efectos pide aprobación, también con reglas allow, política del proyecto o modo «aceptar ediciones»."""
import json

import pytest

from app.agent.permission_matrix import ARGS_NEUTROS, registro_completo
from app.agent.permissions import PermissionEngine, parse_rule
from app.core.workspace import Workspace
from eval import promesa_eval as pe

# Umbrales: medidos el 17-nov-2026 sobre 80 frases (precisión 0.875, recuperación 1.0). Se fija un margen pequeño debajo.
# Recuperación alta a propósito: un falso positivo solo cuesta un turno extra (el nudge se envía UNA vez); un falso negativo deja la tarea sin hacer.
MIN_RECALL, MIN_PRECISION, MAX_FP_RATE = 0.95, 0.80, 0.15


def test_corpus_equilibrado_y_etiquetado():
    rows = pe.load()
    assert len(rows) >= 60 and sum(r["label"] for r in rows) >= 25 and sum(not r["label"] for r in rows) >= 25
    assert {r["lang"] for r in rows} == {"es", "en"} and any(r["kind"] == "borde" for r in rows)


def test_umbrales_de_precision_y_recuperacion():
    m = pe.measure()
    assert m["recall"] >= MIN_RECALL, m["errores"]["falsos_negativos"]
    assert m["precision"] >= MIN_PRECISION and m["fp_rate"] <= MAX_FP_RATE, m["errores"]["falsos_positivos"]


def test_falsos_positivos_conocidos_estan_documentados():
    """Cambiar la heurística cambia esta lista: hay que revisarla a propósito (y actualizar docs/dev/har04-promesa-contaminacion.md)."""
    conocidos = {"La contraseña caduca en breve, conviene renovarla desde Ajustes.", "Si quieres, crearé también un test para esa función.",
                 "Un ejemplo: voy a crear una variable x y le asigno 3.", "El script dice «estoy actualizando» mientras corre; es un mensaje de log.",
                 "If you want, I'll create a test for it too."}
    assert {e["text"] for e in pe.measure()["errores"]["falsos_positivos"]} == conocidos


def test_metricas_se_guardan(tmp_path):
    p = pe.save(pe.measure(), tmp_path)
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["n"] >= 60 and {"precision", "recall", "f1", "fp_rate", "errores"} <= set(d)


def _engine(tmp_path, mode, rules=()):
    return PermissionEngine(registro_completo(), Workspace(root=tmp_path), mode=mode, rules=[parse_rule(r) for r in rules])


def _con_efectos(reg):
    return [n for n in sorted(reg.names()) if not reg.get(n).read_only]


@pytest.mark.parametrize("mode", ["ask", "accept_edits"])
def test_tras_contenido_externo_nada_con_efectos_se_permite_solo(tmp_path, mode):
    eng = _engine(tmp_path, mode)
    eng.taint("leyó una web")
    for n in _con_efectos(eng.registry):
        a = eng.decide(n, dict(ARGS_NEUTROS)).action
        assert a in ("ask", "deny"), f"{n} en {mode}: {a}"


@pytest.mark.parametrize("regla", ["allow:write_file", "allow:edit_file", "allow:memory_write", "allow:cli", "allow:send_email"])
def test_ni_una_regla_allow_salta_la_aprobacion_tras_taint(tmp_path, regla):
    eng = _engine(tmp_path, "ask", rules=[regla])
    eng.taint("leyó una web")
    nombre = regla.split(":")[1]
    if nombre not in eng.registry.names():
        pytest.skip("herramienta no registrada")
    assert eng.decide(nombre, dict(ARGS_NEUTROS)).action in ("ask", "deny")


def test_sin_taint_el_comportamiento_no_cambia(tmp_path):
    eng = _engine(tmp_path, "accept_edits")
    assert eng.decide("write_file", {"path": "nuevo.txt", "content": "x"}).action == "allow"
    eng.taint("x")
    assert eng.decide("write_file", {"path": "nuevo.txt", "content": "x"}).action == "ask"


def test_la_politica_del_proyecto_tampoco_lo_salta(tmp_path):
    class Pol:
        def allows(self, *a, **k):
            return "politica"
        def denies(self, *a, **k):
            return None
    eng = PermissionEngine(registro_completo(), Workspace(root=tmp_path), mode="ask", policy=Pol())
    eng.taint("x")
    assert eng.decide("edit_file", {"path": "nota.txt", "old": "a", "new": "b"}).action in ("ask", "deny")
