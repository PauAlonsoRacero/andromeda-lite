"""AUDIT-HAR · auditoría del harness y del tool calling (30-nov). Ollama FALSO: salidas construidas que imitan los fallos medidos el
26-nov (eval/results/evaluacion-rapido-20261126.md, harness-multi-rapido-20261126.json). Lo que solo se confirma con modelos reales
queda en ./evaluar-auto.command."""
from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from app.agent import budget  # noqa: E402
from app.agent.coerce import example_for, normalize_tool_name  # noqa: E402
from app.agent.edit_apply import EditError, apply_edit  # noqa: E402
from app.agent.loop import AgentLoop, ModelReply, parse_structured, parse_structured_rescatando, rescue_calls  # noqa: E402
from app.agent.promesa import promete  # noqa: E402
from app.agent.tools import Tool, ToolContext, ToolError, default_registry  # noqa: E402
from app.core.workspace import Workspace  # noqa: E402

W = {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}
G = {"get_weather", "read_file", "send_email"}
ROMA = {"name": "get_weather", "arguments": {"city": "Roma"}}
LISBOA = {"name": "get_weather", "arguments": {"city": "Lisboa"}}


def _ws() -> Workspace:
    root = Path(tempfile.mkdtemp()) / "ws"
    root.mkdir()
    w = Workspace(root=root.resolve())
    w.checkpoint = w.versions.begin("c", "t", "a")
    (root / "notas.txt").write_text("hola\n")
    (root / "app.py").write_text("def f(a, b):\n    return a - b\n")
    return w


def _loop(respuestas, *, tool_mode="native", max_rounds=8):
    it, vistos = iter(respuestas), []

    async def chat(msgs, opts):
        vistos.append(list(msgs))
        try:
            return next(it)
        except StopIteration:
            return ModelReply('{"message": "fin", "tool_calls": []}' if tool_mode == "structured" else "fin")
    reg = default_registry()
    reg.register(Tool("get_weather", "Tiempo de una ciudad.", W, lambda c, a: f"sol en {a['city']}", read_only=True))
    lp = AgentLoop(reg, chat, ToolContext(_ws()), tool_mode=tool_mode, max_rounds=max_rounds)
    r = asyncio.run(lp.run([{"role": "user", "content": "x"}]))
    return lp, r, vistos


def _tools(lp):
    return [e for e in lp.events if e.get("type") == "tool"]


# ── AUDIT-TC-01 · rescate tolerante en native ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("texto,esperado", [
    ("```json\n{'name': 'get_weather', 'arguments': {'city': 'Roma'}}\n```", [ROMA]),                         # comillas simples
    ('```json\n{"name": "get_weather", "arguments": {"city": "Roma",},}\n```', [ROMA]),                       # comas finales
    ('```json\n{"name": "get_weather", "arguments": {"city": "Roma"}}\n'
     '{"name": "get_weather", "arguments": {"city": "Lisboa"}}\n```', [ROMA, LISBOA]),                       # dos en un bloque
    ('Consulto: {"name": "get_weather", "arguments": {"city": "Roma"}} y te digo.', [ROMA]),                 # JSON suelto en prosa
    ('```tool_code\nget_weather(city="Roma")\nget_weather(city="Lisboa")\n```', [ROMA, LISBOA]),             # estilo Gemma
    ("<tool_call>\n<function=get_weather>\n<parameter=city>\nRoma\n</parameter>\n</function>\n</tool_call>", [ROMA]),   # XML
    ('```json\n{"name": "getWeather", "arguments": {"city": "Roma"}}\n```', [ROMA]),                          # camelCase
    ('```json\n{"type": "function", "function": {"name": "get_weather", "arguments": "{\\"city\\": \\"Roma\\"}"}}\n```', [ROMA]),
])
def test_rescate_formatos_frecuentes(texto, esperado):
    assert rescue_calls(texto, G) == esperado


@pytest.mark.parametrize("texto", [
    "Puedes usar get_weather para saber el tiempo.",
    'Así se haría:\n```python\ndef get_weather(city):\n    return city\nprint(get_weather("Roma"))\n```',
    '```python\nget_weather(city="Roma")\n```',                                     # ```python es código de respuesta, no llamada
    'La función get_weather(city="Roma") devuelve el tiempo.',
    '```tool_code\nimport os\nget_weather(city="Roma")\n```',                        # algo que no es una llamada: nada
    '```tool_code\nget_weather(city=os.environ)\n```',                               # valor no literal: nada (nunca se ejecuta)
    '<think>{"name": "get_weather", "arguments": {"city": "Roma"}}</think>Hace sol.',
    '{"city": "Roma"}',
])
def test_rescate_sin_falsos_positivos(texto):
    assert rescue_calls(texto, G) == []


def test_rescate_json_suelto_no_duplica_objetos_anidados():
    t = 'Hago esto: {"name": "send_email", "arguments": {"to": "a@b.c", "subject": "x", "meta": {"name": "read_file"}}}'
    assert [c["name"] for c in rescue_calls(t, G)] == ["send_email"]


# ── AUDIT-TC-02 · structured: formas fuera de la gramática y llamada dentro de "message" ─────────────────────────────────────
@pytest.mark.parametrize("contenido", [
    '{"name": "get_weather", "arguments": {"city": "Roma"}}',
    '{"message": "", "tool_calls": {"name": "get_weather", "arguments": {"city": "Roma"}}}',
    '{"message": "", "tool_calls": [{"function": {"name": "get_weather", "arguments": "{\\"city\\": \\"Roma\\"}"}}]}',
    '{"message": "", "tool_calls": [{"tool": "get_weather", "args": {"city": "Roma"}}]}',
    "{'message': '', 'tool_calls': [{'name': 'get_weather', 'arguments': {'city': 'Roma'}}]}",
])
def test_parse_structured_tolerante(contenido):
    assert parse_structured(contenido).tool_calls == [ROMA]


def test_parse_structured_lista_y_negativos():
    assert parse_structured('[{"name": "get_weather", "arguments": {"city": "Roma"}}]').tool_calls == [ROMA]
    assert parse_structured("[1, 2]").tool_calls == []
    assert parse_structured('{"message": "hola", "tool_calls": []}').content == "hola"
    assert parse_structured("no soy json").content == "no soy json"


def test_structured_llamada_escrita_en_message_se_ejecuta():
    """26-nov: flint/gemma3 `multi-correo-2` y mimo `simple-leer-0` = sin_llamada en structured."""
    msg = ('{"message": "```json\\n{\\"name\\": \\"read_file\\", \\"arguments\\": {\\"path\\": \\"notas.txt\\"}}\\n```", '
           '"tool_calls": []}')
    p = parse_structured_rescatando(msg, {"read_file"})
    assert p.tool_calls == [{"name": "read_file", "arguments": {"path": "notas.txt"}}] and p.recuperadas == 1
    lp, r, _ = _loop([ModelReply(msg)], tool_mode="structured")
    assert [(e["name"], e["ok"]) for e in _tools(lp)] == [("read_file", True)]
    assert any(e.get("type") == "tool_call_recovered" for e in lp.events)


def test_structured_respuesta_normal_no_inventa_llamadas():
    p = parse_structured_rescatando('{"message": "Usa read_file si quieres.", "tool_calls": []}', {"read_file"})
    assert p.tool_calls == [] and p.content == "Usa read_file si quieres."


def test_pista_structured_pide_llamar_si_la_peticion_es_clara():
    from app.agent.loop import _structured_hint
    h = _structured_hint([])
    assert "llámala YA" in h and "no pidas datos opcionales" in h


# ── AUDIT-TC-03 · bucles: la misma escritura idéntica repetida ────────────────────────────────────────────────────────────
def test_escritura_identica_repetida_para_por_bucle():
    """26-nov: phi3.5 `bucle_rondas` hasta el tope. Antes: 24 escrituras y parada por rondas (25)."""
    w = ModelReply("", tool_calls=[{"name": "write_file", "arguments": {"path": "x.txt", "content": "igual"}}])
    lp, r, _ = _loop([w] * 30, max_rounds=25)
    assert r.stop_reason == "loop" and r.rounds <= 6 and len(_tools(lp)) <= 4


def test_detector_escrituras_seguidas_y_legitimas():
    d = budget.RepetitionDetector()
    assert [d.observe_call("write_file", {"p": 1}, mutating=True) for _ in range(3)] == ["ok", "warn", "stop"]
    d = budget.RepetitionDetector()            # «tests → editar → tests» sigue siendo legítimo
    niveles = []
    for k in range(5):
        niveles.append(d.observe_call("run_command", {"command": "pytest"}, mutating=True))
        d.note_change()
        niveles.append(d.observe_call("edit_file", {"find": str(k)}, mutating=True))
        d.note_change()
    assert set(niveles) == {"ok"}


# ── AUDIT-TC-05 · edit_file: cambio ya aplicado y find == replace ─────────────────────────────────────────────────────────
def test_edit_ya_aplicado_lo_dice():
    with pytest.raises(EditError) as e:
        apply_edit("def f(a, b):\n    return a + b\n", "return a - b", "return a + b")
    assert "YA está en el archivo" in str(e.value) and "línea 2" in str(e.value)


def test_edit_replace_corto_no_afirma_que_ya_esta():
    with pytest.raises(EditError) as e:
        apply_edit("x = 1\ny = 2\n", "z = 3", "x")
    assert "YA está" not in str(e.value)


def test_find_igual_a_replace_explica_que_hacer():
    with pytest.raises(EditError) as e:
        apply_edit("a\n", "a", "a")
    assert "texto NUEVO" in str(e.value)


# ── AUDIT-TC-06 · ruta de ejemplo copiada y ruta parecida ─────────────────────────────────────────────────────────────────
def test_ruta_de_ejemplo_copiada_lo_dice_y_da_rutas_reales():
    """26-nov: phi3.5 leyó «carpeta/archivo.txt» (el valor de muestra del ejemplo) 5 veces."""
    ws = _ws()
    with pytest.raises(ToolError) as e:
        default_registry().call("read_file", {"path": "carpeta/archivo.txt"}, ToolContext(ws))
    assert "EJEMPLO" in str(e.value) and "notas.txt" in str(e.value)


def test_ruta_inexistente_sugiere_la_parecida():
    with pytest.raises(ToolError) as e:
        default_registry().call("read_file", {"path": "nota.txt"}, ToolContext(_ws()))
    assert "Rutas parecidas que sí existen: notas.txt" in str(e.value)


# ── AUDIT-TC-09 / 10 / 11 · llamadas de más, ejemplo con lo del modelo, nombre de herramienta ──────────────────────────────
def test_mas_de_8_llamadas_avisa_de_las_ignoradas():
    lp, r, vistos = _loop([ModelReply("", tool_calls=[{"name": "get_weather", "arguments": {"city": f"c{i}"}} for i in range(10)])])
    assert len(_tools(lp)) == 8
    assert any("se ignoraron 2 llamada(s)" in str(m.get("content")) for m in vistos[-1])


def test_ejemplo_del_error_conserva_lo_que_el_modelo_mando_bien():
    sch = default_registry().get("write_file").parameters
    assert '"path": "informe.md"' in example_for("write_file", sch, base={"path": "informe.md"})
    assert '"path": "carpeta/archivo.txt"' in example_for("write_file", sch)          # sin base, como antes


def test_nombre_de_herramienta_normalizado_solo_si_es_unico():
    assert normalize_tool_name("functions.read_file", ["read_file"]) == "read_file"
    assert normalize_tool_name("readFile", ["read_file"]) == "read_file"
    assert normalize_tool_name("Read-File", ["read_file"]) == "read_file"
    assert normalize_tool_name("leer_archivo", ["read_file"]) is None                 # nunca traduce
    lp, r, _ = _loop([ModelReply("", tool_calls=[{"name": "readFile", "arguments": {"path": "notas.txt"}}])])
    assert [(e["name"], e["ok"]) for e in _tools(lp)] == [("read_file", True)]


def test_herramienta_desconocida_lista_las_disponibles():
    with pytest.raises(ToolError) as e:
        default_registry().call("leer_archivo", {"path": "x"}, ToolContext(_ws()))
    assert "Disponibles:" in str(e.value) and "read_file" in str(e.value)


# ── AUDIT-TC-08 · promesas de usar una herramienta ───────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("t", ["Voy a consultar el tiempo en Roma.", "Procedo a leer el fichero de notas.",
                               "Déjame revisar el archivo primero.", "Let me check the weather in London.",
                               "I'll read the file and tell you."])
def test_promesa_de_usar_herramienta(t):
    assert promete(t)


@pytest.mark.parametrize("t", ["Voy a explicarte cómo funciona.", "Let me know if you need anything else.",
                               "He leído el archivo: dice hola.", "Déjame saber si quieres algo más."])
def test_promesa_sin_falsos_positivos(t):
    assert not promete(t)
