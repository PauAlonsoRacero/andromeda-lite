"""15.3 — esfuerzo escalado: clasificación determinista y apagado por defecto."""
import pytest

from app.agent import budget

SIMPLE = ["¿Qué hace la función parse_version?", "Hola, ¿qué hora es en Tokio?", "Explícame qué es un decorador en Python.",
          "¿Qué significa este error: KeyError?", "Dime la capital de Francia.", "Resume este texto en una línea: hola mundo.",
          "¿Cuál es la diferencia entre list y tuple?", "Traduce 'good morning' al español.", "¿Para qué sirve el archivo README.md?",
          "¿Qué versión de Python usa el proyecto?"]
NORMAL = ["Arregla el bug de backend/app/mcp/deferred.py cuando max no es numérico y añade un test.",
          "Crea una función que convierta fechas y documenta el uso en README.md.",
          "Actualiza config/cli_profiles/aws.yaml para bloquear file:// y escribe el test correspondiente en tests/test_cli.py.",
          "Renombra la variable foo a bar en src/app.js y en src/utils.js, y comprueba que los tests pasan.",
          "Añade validación de entrada al endpoint de login en routes/auth.py y prueba los casos límite.",
          "Corrige el formato de las tablas en MessageBubble.jsx y actualiza index.css para que se vean bien."]
LARGO = ["Refactoriza todo el proyecto para usar async: 1. migra los endpoints, 2. actualiza los tests, 3. reescribe el cliente, "
         "4. documenta en docs/api.md, 5. elimina el código muerto de utils.py y helpers.py.",
         "Implementa en todo el proyecto un sistema de plugins: crea plugins/base.py, plugins/loader.py, integra en app.py, "
         "añade tests en tests/test_plugins.py y actualiza README.md y CHANGELOG.md.",
         "Migra toda la capa de datos de sqlite a duckdb:\n- models.py\n- store.py\n- migrations/001.sql\n- tests/test_store.py\n- docs/db.md\n"
         "y corrige todos los usos en el resto del proyecto."]


@pytest.mark.parametrize("p", SIMPLE)
def test_simple(p):
    assert budget.classify_effort(p) == "simple", p


@pytest.mark.parametrize("p", NORMAL)
def test_normal(p):
    assert budget.classify_effort(p) == "normal", p


@pytest.mark.parametrize("p", LARGO)
def test_largo(p):
    assert budget.classify_effort(p, folder=True) == "largo", p


def test_apagado_por_defecto_no_cambia_nada(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_SCALED_EFFORT", raising=False)
    assert budget.effort_steps("¿Qué hora es?", "chat") == budget.max_steps("chat") == 15


def test_activado_escala_y_no_supera_el_tope(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SCALED_EFFORT", "1")
    assert budget.effort_steps("¿Qué hora es?", "chat") == 4
    assert budget.effort_steps(NORMAL[0], "chat") == 12
    assert budget.effort_steps(LARGO[0], "chat") == 15 and budget.effort_steps(LARGO[0], "code") == 25
    monkeypatch.setenv("ANDROMEDA_MAX_STEPS_CHAT", "6")
    assert budget.effort_steps(NORMAL[0], "chat") == 6                  # nunca por encima del tope configurado
