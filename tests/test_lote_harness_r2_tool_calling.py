"""Lote HARNESS-RONDA2 · mejoras de tool calling (evidencia del banco del 24-nov). Ollama FALSO; nada real.

  · reparación de argumentos contra el JSON Schema (mimo native: 36 `argumentos_invalidos` en tools, 21 en HAR-05);
  · parser tolerante (gemma4 Code native: 22 %, responde en texto sin llamar a nada = `sin_llamada`);
  · <think> fuera antes de parsear; JSON roto: reintento con tope; ejemplo mínimo por herramienta; gramática por herramienta opcional;
  · menos herramientas para modelos pequeños (poda por relevancia, configurable por perfil).
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

from app.agent.coerce import coerce_args  # noqa: E402
from app.agent.loop import AgentLoop, ModelReply, parse_structured  # noqa: E402
from app.agent.tools import ToolArgError, ToolContext, default_registry  # noqa: E402
from app.core.workspace import Workspace  # noqa: E402


def _ws(tmp: Path) -> Workspace:
    root = tmp / "ws"
    root.mkdir(exist_ok=True)
    w = Workspace(root=root.resolve())
    w.checkpoint = w.versions.begin("c", "turno", "agente")
    return w


def loop_falso(respuestas, *, tool_mode="native", ws=None, **kw):
    """Bucle real con un `chat` de guion. Devuelve (loop, vistos) — vistos[i] = mensajes enviados en la llamada i."""
    import tempfile
    ws = ws or _ws(Path(tempfile.mkdtemp()))
    vistos, it = [], iter(respuestas)

    async def chat(messages, opts):
        vistos.append(list(messages))
        chat.opts.append(dict(opts))
        return next(it)
    chat.opts = []
    loop = AgentLoop(default_registry(), chat, ToolContext(ws), tool_mode=tool_mode, **kw)
    loop.vistos_opts = chat.opts
    return loop, vistos


TIMER = {"type": "object", "properties": {"minutes": {"type": "integer"}}, "required": ["minutes"]}


# ── reparación de argumentos ───────────────────────────────────────────────────────────────────────────────────────────
def test_enum_sin_distinguir_mayusculas():
    sch = {"type": "object", "properties": {"modo": {"type": "string", "enum": ["append", "overwrite"]}}}
    c = coerce_args("x", sch, {"modo": "APPEND"})
    assert c.args == {"modo": "append"} and any("enum" in n for n in c.notes)


def test_numero_con_unidades_y_texto():
    assert coerce_args("set_timer", TIMER, {"minutes": "5 minutes"}).args == {"minutes": 5}
    assert coerce_args("set_timer", TIMER, {"minutes": "10 min"}).args == {"minutes": 10}
    assert coerce_args("set_timer", TIMER, {"minutes": "cinco"}).args == {"minutes": "cinco"}      # no se inventa nada


def test_unico_obligatorio_que_falta_toma_el_unico_desconocido_compatible():
    c = coerce_args("set_timer", TIMER, {"duration": 5})
    assert c.args == {"minutes": 5} and any("duration" in n and "minutes" in n for n in c.notes)
    c2 = coerce_args("set_timer", TIMER, {"duration": 5, "label": "té"})             # dos candidatos: ambiguo, no se toca
    assert "minutes" not in c2.args


def test_argumentos_envueltos_o_como_cadena_json(tmp_path):
    ws = _ws(tmp_path)
    ws.write("a.txt", "hola\n")
    reg, ctx = default_registry(), ToolContext(ws)
    assert "hola" in reg.call("read_file", '{"path": "a.txt"}', ctx)
    assert "hola" in reg.call("read_file", {"arguments": {"path": "a.txt"}}, ctx)
    assert any("cadena JSON" in " ".join(c["notes"]) or "envuelt" in " ".join(c["notes"]) for c in ctx.extra.get("coercions", []))


def test_error_dirigido_con_ejemplo_valido(tmp_path):
    with pytest.raises(ToolArgError) as e:
        default_registry().call("read_file", {"nada": 1, "otra": 2}, ToolContext(_ws(tmp_path)))
    assert "Ejemplo válido" in str(e.value) and "path" in str(e.value)


# ── <think> y JSON estructurado tolerante ─────────────────────────────────────────────────────────────────────────────
def test_structured_quita_think_y_bloque_json():
    r = parse_structured('<think>pienso en "comillas" {raro</think>{"message": "hola", "tool_calls": []}')
    assert r.content == "hola"
    r = parse_structured('```json\n{"message": "", "tool_calls": [{"name": "read_file", "arguments": {"path": "a"}}]}\n```')
    assert r.tool_calls == [{"name": "read_file", "arguments": {"path": "a"}}]
    r = parse_structured('{"message": "ok", "tool_calls": []}\nEspero que sirva.')
    assert r.content == "ok"


def test_think_no_cuenta_como_texto_final():
    loop, _ = loop_falso([ModelReply(content="<think>razono mucho</think>Respuesta.")])
    res = asyncio.run(loop.run([{"role": "user", "content": "hola"}]))
    assert res.text == "Respuesta."
    loop, _ = loop_falso([ModelReply(content="<think>sin cerrar, se cortó")])
    res = asyncio.run(loop.run([{"role": "user", "content": "hola"}]))
    assert "sin cerrar" not in res.text


def test_json_roto_reintento_con_tope_configurable():
    roto = '{"message": "x", "tool_calls": [{"name": "read_file", "arguments": {"path": "a'
    loop, vistos = loop_falso([ModelReply(content=roto), ModelReply(content=roto), ModelReply(content='{"message": "fin", "tool_calls": []}')],
                              tool_mode="structured", json_retry_max=2)
    res = asyncio.run(loop.run([{"role": "user", "content": "hola"}]))
    assert res.text == "fin" and loop.json_broken == 2
    loop, _ = loop_falso([ModelReply(content=roto), ModelReply(content=roto)], tool_mode="structured")
    asyncio.run(loop.run([{"role": "user", "content": "hola"}]))
    assert loop.json_broken == 1                                                     # por defecto, como antes: un aviso


def test_pista_structured_lleva_ejemplo_minimo_por_herramienta():
    from app.agent.loop import _structured_hint
    sch = [{"type": "function", "function": {"name": "set_timer", "description": "Temporizador.", "parameters": TIMER}}]
    h = _structured_hint(sch)
    assert 'Ejemplo: {"name": "set_timer", "arguments": {"minutes": 1}}' in h


def test_gramatica_por_herramienta_opcional():
    from app.agent.loop import _structured_schema
    sch = [{"type": "function", "function": {"name": "set_timer", "description": "T.", "parameters": TIMER}}]
    g = _structured_schema(["set_timer"], esquemas=sch)
    item = g["properties"]["tool_calls"]["items"]
    assert item["anyOf"][0]["properties"]["name"] == {"const": "set_timer"}
    assert item["anyOf"][0]["properties"]["arguments"]["required"] == ["minutes"]
    assert "anyOf" not in _structured_schema(["set_timer"])["properties"]["tool_calls"]["items"]       # por defecto, igual que antes


def test_gramatica_por_herramienta_se_usa_si_el_perfil_lo_pide():
    loop, _ = loop_falso([ModelReply(content='{"message": "ok", "tool_calls": []}')], tool_mode="structured", gramatica_args=True)
    asyncio.run(loop.run([{"role": "user", "content": "hola"}]))
    assert "anyOf" in json.dumps(loop.vistos_opts[0]["format"])


# ── parser tolerante (llamada descrita en texto) ──────────────────────────────────────────────────────────────────────
def test_llamada_en_bloque_json_se_rescata_y_pasa_por_permisos(tmp_path):
    ws = _ws(tmp_path)
    bloque = 'Voy a crearlo:\n```json\n{"name": "write_file", "arguments": {"path": "hola.txt", "content": "hola"}}\n```'
    loop, _ = loop_falso([ModelReply(content=bloque), ModelReply(content="Hecho.")], ws=ws)
    res = asyncio.run(loop.run([{"role": "user", "content": "crea hola.txt"}]))
    assert ws.read("hola.txt") == "hola" and res.text == "Hecho."
    assert any(e.get("type") == "tool_call_recovered" and e.get("names") == ["write_file"] for e in res.events)


def test_rescate_formatos_tool_call_y_tool_input(tmp_path):
    from app.agent.loop import rescue_calls
    nombres = {"read_file", "write_file"}
    assert rescue_calls('<tool_call>{"name": "read_file", "arguments": {"path": "a"}}</tool_call>', nombres) == \
        [{"name": "read_file", "arguments": {"path": "a"}}]
    assert rescue_calls('{"tool": "read_file", "input": {"path": "a"}}', nombres) == [{"name": "read_file", "arguments": {"path": "a"}}]
    assert rescue_calls('```json\n{"name": "borrar_todo", "arguments": {}}\n```', nombres) == []            # solo herramientas que existen
    assert rescue_calls("Usa read_file para leerlo.", nombres) == []                                         # texto normal: nada
    assert rescue_calls('<think>{"name": "read_file", "arguments": {"path": "a"}}</think>Listo.', nombres) == []   # nunca desde el razonamiento


def test_rescate_respeta_modo_plan(tmp_path):
    ws = _ws(tmp_path)
    bloque = '```json\n{"name": "write_file", "arguments": {"path": "x.txt", "content": "x"}}\n```'
    loop, _ = loop_falso([ModelReply(content=bloque)], ws=ws, mode="plan")
    asyncio.run(loop.run([{"role": "user", "content": "planifica"}]))
    assert not (ws.root / "x.txt").exists()


# ── menos herramientas para modelos pequeños ─────────────────────────────────────────────────────────────────────────
def _sch(n, d=""):
    return {"type": "function", "function": {"name": n, "description": d or n, "parameters": {"type": "object", "properties": {}}}}


def test_poda_por_relevancia_conserva_nucleo_y_las_pedidas():
    from app.agent.tool_prune import podar
    todas = [_sch("read_file", "Lee un archivo"), _sch("write_file", "Escribe un archivo"), _sch("edit_file", "Edita"),
             _sch("list_dir", "Lista carpeta"), _sch("web_fetch", "Descarga una página web"), _sch("send_email", "Envía un correo"),
             _sch("query_data", "Consulta datos CSV"), _sch("calendar_add", "Añade un evento al calendario"),
             _sch("git_status", "Estado de git"), _sch("run_tests", "Ejecuta los tests")]
    out = podar(todas, "Envía un correo a Ana con el resumen y usa git_status", k=2, tarea="code")
    nombres = [s["function"]["name"] for s in out]
    assert {"read_file", "write_file", "edit_file", "list_dir"} <= set(nombres)          # núcleo de Code
    assert "send_email" in nombres and "git_status" in nombres                            # relevante y pedida por su nombre
    assert "web_fetch" not in nombres and "calendar_add" not in nombres
    assert podar(todas[:5], "x", k=8, tarea="code") == todas[:5]                          # pocas herramientas: no se toca


def test_poda_viene_del_perfil_solo_con_evidencia(tmp_path):
    from app.core import tool_profile as tp
    datos = {"m:3b": {"harness": {"ajustes": {"poda_herramientas": {"estado": "propuesto", "valor": 6, "motivo": "x"}}}}}
    assert tp.resolve("m:3b", ["tools"], data=datos)["tool_prune_k"] == 6
    assert tp.resolve("otro:3b", ["tools"], data=datos)["tool_prune_k"] is None
