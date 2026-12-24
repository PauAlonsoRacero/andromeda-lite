"""P54 §3: propiedades del enrutado (sin Hypothesis: casos aleatorios con semilla fija, deterministas)."""
import random

from app.core.routing.cascade import LEVELS, next_level
from app.core.routing.router_v2 import route

PROMPTS = ["hola", "explica la relatividad general con detalle y ejemplos", "def f(x): return x*2  # optimiza esto",
           "resuelve la integral de x^2 dx", "traduce 'gato' al inglés", "usa la máxima potencia para un ensayo largo",
           "responde rápido: ¿2+2?", "describe esta imagen"]


def _caso(rng):
    modelos = {lv: f"m-{lv}" for lv in LEVELS if rng.random() < 0.8} or {"mid": "m-mid"}
    caps = {m: {"vision": rng.choice([True, False, None]), "tools": rng.choice([True, False, None]), "ctx_max": None}
            for m in modelos.values()}
    cargado = rng.choice(list(modelos.values()) + [None])
    return modelos, caps, cargado


def test_requisitos_duros_siempre_respetados_y_swap_no_los_salta():
    rng = random.Random(54)
    for _ in range(300):
        modelos, caps, cargado = _caso(rng)
        imgs, tools = rng.choice([0, 1]), rng.choice([False, True])
        dec, f, _t = route(rng.choice(PROMPTS), model_by_level=modelos, caps=lambda m: caps[m], loaded_model=cargado,
                           images=imgs, needs_tools=tools, cfg={"v2": True})
        elegibles = {lv for lv, m in modelos.items()
                     if (not imgs or caps[m]["vision"] is True) and (not tools or caps[m]["tools"] is True)}
        if elegibles:
            assert dec.level in elegibles, (dec, modelos, caps, imgs, tools)


def test_cascada_sube_como_maximo_un_nivel():
    for lv in LEVELS:
        sig = next_level(lv)
        assert sig is None or LEVELS.index(sig) == LEVELS.index(lv) + 1
        assert next_level(lv, {lv}) is None or LEVELS.index(next_level(lv, {lv})) == LEVELS.index(lv) + 1
