"""F34 — el detector de temas sensibles distingue frases personales de palabras sueltas."""
import pytest

from app.memory.structure import es_sensible

# Falsos positivos verificados en la auditoría: ninguno debe marcarse.
NO_SENSIBLES = [
    "El peso del modelo es de 4 GB",
    "El partido del domingo es a las cinco",
    "Gira a la derecha en la rotonda",
    "El transformer usa atención multi-cabeza",
    "Trabajo con redes trans-oceánicas de fibra",
    "Mi color favorito es el azul",
    "Quiero aprender Rust",
    "La derecha del layout tiene el menú",
    "Ajusta los pesos de la red neuronal",
    "El voto de confianza del equipo fue unánime en la reunión",
    "Hay una dieta de recursos en el servidor",
    "El adiós de la película me gustó",
    "Vot el pla de projecte",                                   # catalán sin patrón personal
    "The therapy of garbage collection is tuning",
    "Estoy cansado de este bug",
]
# Lo que el usuario cuenta sobre sí mismo SÍ es sensible.
SENSIBLES = [
    "Quiero bajar de peso",
    "Tengo diabetes tipo 2",
    "Sufro de ansiedad desde hace años",
    "Voy a terapia los jueves",
    "Mi diagnóstico es TDAH",
    "Tomo antidepresivos por la mañana",
    "Estoy embarazada de tres meses",
    "Soy católico practicante",
    "Soy ateo",
    "Voto a Podemos desde 2016",
    "Soy de izquierdas",
    "Soy gay",
    "Me considero bisexual",
    "Mi orientación sexual no es asunto de nadie",
    "I have anxiety and take medication",
    "I'm a Muslim",
    "Mi peso es 82 kg",
]


@pytest.mark.parametrize("t", NO_SENSIBLES)
def test_no_marca_palabras_sueltas(t):
    assert not es_sensible(t), t


@pytest.mark.parametrize("t", SENSIBLES)
def test_marca_lo_personal(t):
    assert es_sensible(t), t
