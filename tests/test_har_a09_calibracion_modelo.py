"""HAR-A09: ratio car/token calibrado POR MODELO con prompt_eval_count de Ollama, persistido, con su error medido. Sin valores inventados:
sin muestras suficientes del modelo se usa el del idioma (y sin muestras, el 4,0 de siempre)."""
from app.context.meter import DEFAULT_CHARS_PER_TOKEN, MIN_MODEL_SAMPLES, ContextMeter, Usage


def _u(model, chars, toks, lang="en", num_ctx=8192):
    return Usage(model, num_ctx, toks, 10, chars, lang)


def test_sin_muestras_usa_el_valor_de_siempre(tmp_path):
    m = ContextMeter(tmp_path / "m.db")
    assert m.chars_per_token("en", "qwen3:8b") == DEFAULT_CHARS_PER_TOKEN
    assert m.model_calibration() == []


def test_ratio_por_modelo_tras_minimo_de_muestras_y_persistido(tmp_path):
    m = ContextMeter(tmp_path / "m.db")
    for _ in range(MIN_MODEL_SAMPLES - 1):
        m.record(_u("a", 3450, 1000))                       # 3,45 car/token medido
    assert m.model_calibration("a")[0]["active"] is False
    m.record(_u("a", 3450, 1000))
    for _ in range(MIN_MODEL_SAMPLES):
        m.record(_u("b", 5000, 1000))                       # otro modelo: 5,0
    assert abs(m.chars_per_token("en", "a") - 3.45) < 1e-6
    assert abs(m.chars_per_token("en", "b") - 5.0) < 1e-6
    assert m.estimate("x" * 3450, "en", model="a") == 1000
    otra = ContextMeter(tmp_path / "m.db")                 # sobrevive al reinicio
    assert abs(otra.chars_per_token("en", "a") - 3.45) < 1e-6
    fila = next(r for r in otra.model_calibration() if r["model"] == "a")
    assert fila["samples"] == MIN_MODEL_SAMPLES and fila["active"] is True and fila["rel_err"] is not None


def test_el_error_se_mide_antes_de_corregir_y_baja(tmp_path):
    m = ContextMeter(tmp_path / "m.db")
    m.record(_u("a", 3000, 1000))                           # estimado con 4,0 → 750; real 1000 → 25 % de error
    assert abs(m.model_calibration("a")[0]["rel_err"] - 0.25) < 1e-3
    for _ in range(20):
        m.record(_u("a", 3000, 1000))
    assert m.model_calibration("a")[0]["rel_err"] < 0.05


def test_muestras_no_creibles_no_calibran(tmp_path):
    m = ContextMeter(tmp_path / "m.db")
    m.record(_u("a", 100, 50))                              # prompt corto
    m.record(_u("a", 4000, 8190))                           # truncado (llega al tope)
    m.record(_u("a", 400, 1000))                            # 0,4 car/token: imposible
    assert m.model_calibration("a") == []
