"""NEW-35: la velocidad del catálogo es una estimación y se marca como tal; los MoE llevan aviso de primer token lento."""
from app.core import model_catalog as mc

BASE = {"name": "x:30b", "params_b": 30, "size_gb": 18, "family": "x", "tier": "T3"}


def _enrich(**kw):
    m = {**BASE, **kw}
    try:
        return mc.enrich_model(m, quant="Q4", user_bandwidth=400, user_vram=24)
    except KeyError as e:                       # campos obligatorios del catálogo real
        raise AssertionError(f"falta campo en el modelo de prueba: {e}")


def test_densa_estimada_sin_aviso_moe():
    e = _enrich()
    assert e["speed_source"] == "estimated" and "moe_warning" not in e


def test_moe_estimado_con_aviso_de_primer_token():
    e = _enrich(active_b=3)
    assert e["speed_source"] == "estimated" and e["moe_warning"] == "first_token_may_be_slow"


def test_sin_hardware_conocido_no_hay_velocidad():
    e = mc.enrich_model(dict(BASE), quant="Q4", user_bandwidth=0, user_vram=0)
    assert "est_tokens_per_sec" not in e and "speed_source" not in e
