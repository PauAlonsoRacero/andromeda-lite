"""W4: el Inspector web de la ventana solo se activa con ANDROMEDA_DEBUG=1 (apagado por defecto)."""
import importlib.util
import os
from pathlib import Path

import pytest

RUTA = Path(__file__).resolve().parents[1] / "desktop.py"


def _desktop():
    antes = dict(os.environ)                      # desktop.py fija variables ANDROMEDA_* al importarse: se restauran
    try:
        return _cargar()
    finally:
        os.environ.clear()
        os.environ.update(antes)


def _cargar():
    spec = importlib.util.spec_from_file_location("desktop_w4", RUTA)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.mark.parametrize("valor,esperado", [("", False), ("0", False), ("1", True), ("true", True), ("ON", True), ("no", False)])
def test_inspector_segun_variable(monkeypatch, valor, esperado):
    monkeypatch.setenv("ANDROMEDA_DEBUG", valor)
    assert _desktop().inspector_web_activo() is esperado


def test_sin_variable_esta_apagado(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_DEBUG", raising=False)
    assert _desktop().inspector_web_activo() is False


def test_la_ventana_se_abre_con_debug_segun_la_variable():
    assert "debug=inspector_web_activo()" in RUTA.read_text(encoding="utf-8")
