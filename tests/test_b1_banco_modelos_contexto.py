"""Lote B1: el banco de modelos de la Prueba carga con el num_ctx y el keep_alive del chat."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.core.inference_tuning import options_from_hardware
from app.inference.load_profile import PROFILES
from app.observability import selftest_scenarios as sc


class _Resp:
    status_code = 200
    text = ""

    def json(self):
        return {"message": {"content": "ok"}, "eval_count": 2, "eval_duration": 1_000_000_000}


def _x(hw):
    enviados = []

    async def ollama(method, path, **kw):
        enviados.append(kw["json"])
        return _Resp()
    app = SimpleNamespace(state=SimpleNamespace(hardware=hw))
    return SimpleNamespace(ollama=ollama, run=SimpleNamespace(app=app)), enviados


HW = SimpleNamespace(total_vram_gb=48, ram_total_gb=48, cpu_cores=16, acceleration="metal")


def test_el_banco_pide_el_mismo_num_ctx_que_el_chat():
    PROFILES.reset()
    x, enviados = _x(HW)
    asyncio.run(sc._generate(x, "m:1", "hola", 8))
    esperado = options_from_hardware({}, HW)["num_ctx"]
    assert enviados[0]["options"]["num_ctx"] == esperado and esperado >= 16384


def test_el_banco_usa_el_keep_alive_del_perfil_no_10m():
    PROFILES.reset()
    x, enviados = _x(HW)
    asyncio.run(sc._generate(x, "m:1", "hola", 8))
    assert enviados[0]["keep_alive"] == PROFILES.get("m:1").keep_alive != "10m"


def test_si_el_chat_ya_fijo_un_perfil_el_banco_lo_respeta():
    PROFILES.reset()
    PROFILES.apply("m:1", {"num_ctx": 32768})
    x, enviados = _x(HW)                                           # el hardware daría 16384, el perfil ya tiene 32768
    asyncio.run(sc._generate(x, "m:1", "hola", 8))
    assert enviados[0]["options"]["num_ctx"] == 32768


def test_sin_hardware_no_inventa_num_ctx():
    PROFILES.reset()
    x, enviados = _x(None)
    asyncio.run(sc._generate(x, "m:1", "hola", 8))
    assert "num_ctx" not in enviados[0]["options"]


def test_reintento_sin_think_conserva_las_opciones():
    PROFILES.reset()
    llamadas = []

    class R400:
        status_code = 400
        text = "does not support think"

    async def ollama(method, path, **kw):
        llamadas.append(kw["json"])
        return R400() if len(llamadas) == 1 else _Resp()
    x = SimpleNamespace(ollama=ollama, run=SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(hardware=HW))))
    asyncio.run(sc._generate(x, "m:1", "hola", 8))
    assert "think" in llamadas[0] and "think" not in llamadas[1]
    assert llamadas[1]["options"]["num_ctx"] == llamadas[0]["options"]["num_ctx"]
    PROFILES.reset()
