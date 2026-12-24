"""1-dic: en las recomendaciones lo medido va antes que los candidatos «sin medir», y los embeddings siguen PRIORITY."""
from app.core import model_recommend as mr


def _m(name, params, **kw):
    return {"name": name, "params_b": params, "fits_status": "apto", "vram_estimated_gb": params * 0.7, **kw}


def test_medido_antes_que_candidato_sin_medir():
    medido = _m("flint:40b", 40)
    nuevo = _m("nuevo:48b", 48, medicion="sin medir", added="2026-11-30")
    assert mr._puntos(medido, "general") > mr._puntos(nuevo, "general")


def test_entre_medidos_sigue_el_orden_de_siempre():
    assert mr._puntos(_m("a:24b", 24), "general") > mr._puntos(_m("b:8b", 8), "general")


def test_embeddings_siguen_la_prioridad_de_la_memoria():
    from app.memory.embeddings import PRIORITY
    primero, ultimo = PRIORITY[0].name, PRIORITY[-1].name
    assert mr._puntos(_m(primero, 0.6), "embeddings") > mr._puntos(_m(ultimo, 0.1), "embeddings")
