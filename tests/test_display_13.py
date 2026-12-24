"""Pantalla y render (1.3): tamaño inicial de ventana, DPI en Windows, NSHighResolutionCapable en macOS."""
import importlib.util
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _desktop():
    spec = importlib.util.spec_from_file_location("desktop_mod", ROOT / "desktop.py")
    m = importlib.util.module_from_spec(spec)
    antes = dict(os.environ)             # desktop.py fija variables ANDROMEDA_* al importarse: no dejarlas puestas
    try:
        spec.loader.exec_module(m)
    finally:
        os.environ.clear()
        os.environ.update(antes)
    return m


def test_ventana_inicial_segun_pantalla():
    d = _desktop()
    assert d.ventana_inicial(None, None) == (1380, 860)
    assert d.ventana_inicial(1366, 768) == (1286, 668)           # portátil pequeño: cabe con margen
    assert d.ventana_inicial(1920, 1080) == (1497, 885)
    assert d.ventana_inicial(2560, 1440) == (1996, 1180)
    assert d.ventana_inicial(3840, 2160) == (2400, 1500)         # tope
    w, h = d.ventana_inicial(1280, 720)
    assert w <= 1280 - 80 and h <= max(640, 720 - 100) and w >= 980 and h >= 640   # el mínimo de la ventana manda


def test_dpi_solo_se_toca_en_windows(monkeypatch):
    d = _desktop()
    monkeypatch.setattr(sys, "platform", "linux")
    d._dpi_por_monitor()                                         # no debe lanzar ni importar ctypes.windll


def test_macos_es_retina_y_windows_consciente_del_dpi():
    spec = (ROOT / "build_desktop.spec").read_text(encoding="utf-8")
    assert '"NSHighResolutionCapable": True' in spec
    src = (ROOT / "desktop.py").read_text(encoding="utf-8")
    assert "SetProcessDpiAwareness(2)" in src


def test_zoom_compensa_unidades_de_viewport():
    """Con zoom de interfaz vh/vw llegan multiplicados: ningún vh/vw 'desnudo' fuera de los fondos decorativos."""
    import re
    css = (ROOT / "frontend/src/styles/index.css").read_text(encoding="utf-8").split("\n")
    malos = [(i + 1, l.strip()) for i, l in enumerate(css)
             if i >= 260 and re.search(r"(?<![\w.\-])\d+(\.\d+)?(vh|vw)\b(?!\s*/)", l) and "translate" not in l and "--vh:" not in l and "--vw:" not in l]
    assert not malos, malos[:5]
