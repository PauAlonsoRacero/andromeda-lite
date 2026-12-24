"""AND-91: capacidad `constrained`, decisión de cuándo activar gramatica_args e informe con/sin restricción (proveedor falso)."""
import asyncio
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from app.agent.loop_support import _structured_schema, gramatica_args_activa  # noqa: E402
from app.inference.backend import OllamaBackend, backend_capabilities  # noqa: E402

ESQ = [{"type": "function", "function": {"name": n, "description": "d", "parameters": {
    "type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}} for n in ("read_file", "list_dir")]


class SinSoporte:
    name = "x"

    async def chat(self, m, o): ...
    async def embed(self, t, m): ...
    async def list_models(self): ...
    async def capabilities(self, m): ...
    async def context_info(self, m): ...


def test_capacidad_constrained():
    assert backend_capabilities(OllamaBackend("http://127.0.0.1:1"))["constrained"] == {"supported": True, "mechanism": "ollama_format"}
    assert backend_capabilities(SinSoporte())["constrained"] == {"supported": False, "mechanism": None}


def test_decision_de_activacion():
    ok = {"constrained": {"supported": True}}
    assert gramatica_args_activa(perfil_flag=True, tool_mode="structured", caps=ok)[0] is True
    assert gramatica_args_activa(perfil_flag=False, tool_mode="structured", caps=ok)[0] is False      # sin evidencia: apagada
    assert gramatica_args_activa(perfil_flag=True, tool_mode="native", caps=ok)[0] is False
    act, motivo = gramatica_args_activa(perfil_flag=True, tool_mode="structured", caps=backend_capabilities(SinSoporte()))
    assert act is False and "validador" in motivo                                                       # sin soporte → validador local


def test_esquema_se_regenera_y_limita_el_enum():
    a = _structured_schema(["read_file", "list_dir"], esquemas=ESQ)["properties"]["tool_calls"]["items"]
    b = _structured_schema(["read_file"], esquemas=ESQ)["properties"]["tool_calls"]["items"]
    assert len(a["anyOf"]) == 2 and len(b["anyOf"]) == 1 and b["anyOf"][0]["properties"]["name"] == {"const": "read_file"}


def test_informe_con_y_sin_restriccion():
    from eval import harness_multi as hm
    casos = [{"name": e["function"]["name"], "arguments": {"path": "a"}} for e in ESQ]
    inf = asyncio.run(hm.informe_restriccion(ESQ, casos))
    b = inf["brazos"]
    assert b["sin_formato"]["fuera_del_enum"] > 0                                   # sin restricción aparece una herramienta fuera del enum
    assert b["formato_nombres"]["fuera_del_enum"] == 0 and b["formato_args"]["fuera_del_enum"] == 0
    assert b["formato_args"]["tasa_validas"] == 1.0 > b["formato_nombres"]["tasa_validas"] > b["sin_formato"]["tasa_validas"] - 1e-9
    assert inf["regenera_al_cambiar_permitidas"] is True and "proveedor FALSO" in hm.informe_restriccion_md(inf)
