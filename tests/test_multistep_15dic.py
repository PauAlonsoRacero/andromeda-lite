"""15-dic: problemas de varios pasos y varias condiciones. Antes puntuaban como triviales (potencia «low», sin razonar)."""
from __future__ import annotations

import pytest

from app.core import multistep
from app.core.linear_orchestrator import decide_power, estimate_level

CAJAS = ("Tengo 3 cajas. En la primera hay el doble de bolas que en la segunda y en la tercera 5 menos que en la primera. "
         "Si en total hay 45 bolas, ¿cuántas hay en cada caja?")
HORARIO = ("Quiero organizar una reunión de 6 personas. Marta no puede el lunes ni el miércoles, Jordi solo puede por la tarde, "
           "Aina trabaja hasta las 15:00 excepto el viernes y la sala está ocupada el jueves. ¿Qué día y franja funciona?")
COCHE = ("Compro un coche de 18.000 € con una entrada del 20 %. El resto lo financio a 4 años al 6 % anual. "
         "Además pago 900 € de seguro al año. ¿Cuánto me cuesta en total?")
EN = "First add the 3 invoices of 120, 85 and 40 euros, then apply 21% VAT to each, and finally tell me if the total is at least 300."


@pytest.mark.parametrize("p", [CAJAS, HORARIO, COCHE, EN])
def test_varios_pasos_suben_a_potencia_alta(p):
    assert multistep.is_multistep(p)
    assert estimate_level(p) in ("high", "ultra")
    assert decide_power(p, user_choice="auto").level in ("high", "ultra")


@pytest.mark.parametrize("p", ["hola, ¿qué tal?", "¿Cuál es la capital de Francia?", "Traduce «gracias» al inglés",
                               "Un portátil cuesta 1200 € y tiene un 15 % de descuento. ¿Cuánto cuesta?"])
def test_lo_sencillo_sigue_sencillo(p):
    assert not multistep.is_multistep(p)
    assert estimate_level(p) in ("low", "mid")


def test_hint_versionado_solo_si_hace_falta():
    from app.core import prompts
    assert multistep.hint("hola") == ""
    h = multistep.hint(CAJAS)
    assert h == prompts.get("razonamiento.varios_pasos")[0]
    assert "condiciones" in h and "paso a paso" in h


def test_el_chat_lleva_el_andamiaje_solo_en_varios_pasos():
    from app.core.streaming import _multistep_hint
    assert _multistep_hint("hola") == ""
    assert _multistep_hint(CAJAS).startswith("\n\n") and "paso a paso" in _multistep_hint(CAJAS)


def test_agente_con_plan_explicito_solo_si_hay_update_plan():
    from app.core import prompts
    h = multistep.agent_hint(CAJAS)
    assert "update_plan" in h and h.startswith(multistep.hint(CAJAS))
    assert prompts.get("razonamiento.varios_pasos_agente")[0] in h
    assert "update_plan" not in multistep.agent_hint(CAJAS, has_plan_tool=False)
    assert multistep.agent_hint("hola") == ""


def test_varios_pasos_cortos_no_cuentan_como_esfuerzo_simple():
    from app.agent.budget import classify_effort
    assert classify_effort("hola") == "simple"
    assert classify_effort(CAJAS) != "simple"
