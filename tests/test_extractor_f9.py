"""F9 — con re.IGNORECASE, [A-Z] casa también minúsculas: «i'm hungry» se guardaba como nombre."""
import pytest

from app.memory.extractor import extract_memories


def _topics(texto):
    return {t for _, _, t in extract_memories(texto)}


@pytest.mark.parametrize("texto", [
    "i'm hungry", "I'm hungry", "i'm tired today", "je suis fatigué",
    "soy de letras", "my dog is named rex", "mi perro se llama rex",
])
def test_f9_minusculas_no_se_toman_por_un_nombre_propio(texto):
    assert "nombre" not in _topics(texto)
    assert "persona" not in _topics(texto)
    assert "ubicacion" not in _topics(texto)


@pytest.mark.parametrize("texto", ["uso el baño", "use the bathroom", "uso un rato el ordenador", "i use my phone"])
def test_f9_uso_no_es_un_stack_si_sigue_un_determinante(texto):
    assert "stack" not in _topics(texto)


@pytest.mark.parametrize("texto,topic", [
    ("i'm Pau", "nombre"), ("my name is pau", "nombre"), ("me llamo pau", "nombre"),
    ("ich heiße Pau", "nombre"), ("je m'appelle pau", "nombre"),
    ("vivo en Badalona", "ubicacion"), ("soy de Badalona", "ubicacion"),
    ("mi hermano se llama Marc", "persona"), ("my dog is named Rex", "persona"),
    ("uso python y docker", "stack"), ("i use Rust", "stack"),
])
def test_f9_los_casos_legitimos_siguen_funcionando(texto, topic):
    assert topic in _topics(texto)
