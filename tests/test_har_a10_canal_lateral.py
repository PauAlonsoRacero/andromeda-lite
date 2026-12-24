"""HAR-A10: en modo `structured` el cuerpo de un archivo grande va por un canal lateral (`@cuerpo:<id>`), fuera del JSON."""
import json

from app.agent import loop as L
from app.agent.loop import AgentLoop, ModelReply
from _har_a_comun import ToolContext, default_registry, guion, run, ws  # noqa: F401


def test_el_aviso_explica_el_canal_y_el_umbral_es_hipotesis():
    h = L._structured_hint([])
    assert "@cuerpo:1" in h and str(L.SIDE_CHANNEL_MIN_CHARS) in h


def test_referencias_y_vallas():
    calls = [{"name": "write_file", "arguments": {"path": "a.html", "content": "@cuerpo:1"}},
             {"name": "write_file", "arguments": {"path": "b", "content": "texto normal"}}]
    assert L.body_refs(calls) == [(0, "content", "1")]
    assert L.strip_fence("```html\n<p>x</p>\n```") == "<p>x</p>\n"
    assert L.strip_fence("sin valla") == "sin valla"


def test_el_cuerpo_se_pide_aparte_y_se_escribe(ws):  # noqa: F811  (fixture importada de _har_a_comun)
    grande = "<html>\n" + "<p>\"comillas\" y \\barras\\</p>\n" * 300 + "</html>\n"
    json_ = json.dumps({"message": "Escribo", "tool_calls": [{"name": "write_file", "arguments": {"path": "i.html", "content": "@cuerpo:1"}}]})
    chat = guion(ModelReply(content=json_), ModelReply(content="```html\n" + grande + "```"),
                 ModelReply(content=json.dumps({"message": "Hecho", "tool_calls": []})),
                 ModelReply(content=json.dumps({"message": "Hecho", "tool_calls": []})))
    eventos = []
    loop = AgentLoop(default_registry(), chat, ToolContext(ws), tool_mode="structured", max_rounds=4, on_event=eventos.append)
    r = run(loop)
    assert r.text.startswith("Hecho") and ws.read("i.html") == grande
    pedido, opts = chat.vistos[1]
    assert "format" not in opts and "i.html" in pedido[-1]["content"]          # sin gramática JSON
    assert any(e.get("type") == "side_body" and e["chars"] == len(grande) for e in eventos)
    assert loop.side_bodies == 1


def test_se_cuenta_el_json_roto():
    chat = guion(ModelReply(content='{"message": "a", "tool_calls": [{"name": "write_file", "arguments": {"content": "sin cerrar'),
                 ModelReply(content=json.dumps({"message": "ok", "tool_calls": []})))
    import tempfile
    from pathlib import Path

    from _har_a_comun import make_ws
    w = make_ws(Path(tempfile.mkdtemp()))
    loop = AgentLoop(default_registry(), chat, ToolContext(w), tool_mode="structured", max_rounds=5)
    run(loop)
    assert loop.json_broken == 1
