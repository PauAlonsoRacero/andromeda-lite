"""Tanda B de mensajes (diseño 12): respuesta con línea de ~72 caracteres y usuario con superficie sutil."""
from pathlib import Path

CSS = (Path(__file__).resolve().parents[1] / "frontend/src/styles/ui12.css").read_text(encoding="utf-8")
SEC = CSS.split("§25", 1)[1]


def test_respuesta_limita_el_texto_a_72ch_sin_recortar_codigo_ni_tablas():
    assert "max-width: 72ch" in SEC and ".msg-ai .bubble-ai" in SEC
    assert "pre, table" in SEC and "max-width: 100%" in SEC


def test_usuario_usa_superficie_sutil_con_mas_especificidad_que_design_11():
    assert "body.design-11 .msg-user .bubble.bubble-user" in SEC and "color-mix" in SEC
    assert "accent-light" in SEC                                       # el texto no se vuelve oscuro sobre fondo traslúcido


def test_respuesta_sigue_sin_burbuja_y_razonamiento_plegado():
    idx = (Path(__file__).resolve().parents[1] / "frontend/src/styles/index.css").read_text(encoding="utf-8")
    assert ".bubble-ai {\n  background: transparent;" in idx
    tb = (Path(__file__).resolve().parents[1] / "frontend/src/components/ThinkingBlock.jsx").read_text(encoding="utf-8")
    assert "<details" in tb and "open={open()}" in tb and "useState" not in tb
