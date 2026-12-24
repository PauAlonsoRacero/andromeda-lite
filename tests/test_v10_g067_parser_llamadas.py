"""SEC-07 / HAR-03 (Plan Maestro v10, G-067): el analizador de llamadas JSON no pierde argumentos anidados."""
import pytest

from app.mcp.executor import extract_json_tool_calls


@pytest.mark.parametrize("texto,esperado", [
    ('{"tool":"x","input":{"a":"b","meta":{"c":1}}}', [{"name": "x", "input": {"a": "b", "meta": {"c": 1}}}]),      # el caso que se perdía
    ('{"tool": "crear", "input": {"labels": [{"n": "bug"}], "body": "usa {llaves} y \\"comillas\\" }"}}',
     [{"name": "crear", "input": {"labels": [{"n": "bug"}], "body": 'usa {llaves} y "comillas" }'}}]),
    ('Voy a buscar.\n{"tool":"a","input":{}}\ny luego\n{ "tool" : "b" , "input" : {"q": {"x": {"y": [1, {"z": 2}]}}} } fin',
     [{"name": "a", "input": {}}, {"name": "b", "input": {"q": {"x": {"y": [1, {"z": 2}]}}}}]),
    ('{"tool":"x","input":{"a":1', []),                                 # JSON cortado: nada, sin excepción
    ('{"tool":"x","input":"no es objeto"}', []),
    ('{"tool":7,"input":{}}', []),
    ('{"otra":"cosa"} y {"tool":"","input":{}}', []),
    ("", []),
])
def test_extrae_llamadas_con_cualquier_anidamiento(texto, esperado):
    assert extract_json_tool_calls(texto) == esperado


def test_no_se_cuelga_con_muchas_llaves_sueltas():
    import time
    t0 = time.perf_counter()
    assert extract_json_tool_calls("{" * 20000 + '{"tool":"x","input":{}}') == [{"name": "x", "input": {}}]
    assert time.perf_counter() - t0 < 2
