"""Regresión: una muestra mal medida (esquemas de herramientas o caché de prefijo) fijaba 0,4 car/token y todo se estimaba ×10."""
from app.context.meter import ContextMeter, Usage


def _u(chars, tokens):
    return Usage("m", 8192, tokens, 10, chars, "es")


def test_muestra_absurda_no_calibra(tmp_path):
    m = ContextMeter(tmp_path / "m.db")
    m.record(_u(900, 4200))                  # 0,21 car/token: el recuento incluía los esquemas de herramientas
    assert m.chars_per_token("es") == 4.0
    m.record(_u(900, 20))                    # 45 car/token: caché de prefijo, solo cuenta lo nuevo
    assert m.chars_per_token("es") == 4.0


def test_muestra_creible_si_calibra(tmp_path):
    m = ContextMeter(tmp_path / "m.db")
    m.record(_u(900, 300))                   # 3 car/token
    assert abs(m.chars_per_token("es") - 3.0) < 1e-6


def test_calibracion_mala_guardada_se_descarta(tmp_path):
    m = ContextMeter(tmp_path / "m.db")
    from app.core.db import open_db
    c = open_db(m.db_path); c.execute("INSERT INTO calibration VALUES('es',0.39,5)"); c.commit(); c.close()
    assert ContextMeter(tmp_path / "m.db").chars_per_token("es") == 4.0
