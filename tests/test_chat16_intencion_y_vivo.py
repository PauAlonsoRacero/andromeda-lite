"""Prueba de Pau (16-dic, nemotron-3.5-lightning:30b, modo agente):
1) una pregunta simple empezaba a escribir sin «Pensando» y el progreso solo se veía al terminar;
2) una consulta normal creó un archivo que nadie pidió;
3) «créame un archivo» devolvió el código en el chat en vez de crearlo;
5) cada modelo improvisaba los pasos (ahora hay estructura por tipo de tarea) y la propuesta de plugin llegaba al final.
"""
import asyncio

import pytest

from app.agent import task_intent as ti
from app.agent.loop import AgentLoop, ModelReply, _think_text
from app.agent.tools import ToolContext, default_registry
from app.core.workspace import Workspace


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    w = Workspace(root=root.resolve())
    w.checkpoint = w.versions.begin("c", "turno", "agente")
    return w


def guion(*replies, deltas=None, thinking=None):
    vistos, it = [], iter(replies)

    async def chat(messages, opts):
        vistos.append(list(messages))
        if thinking and callable(opts.get("on_thinking")):
            for p in thinking:
                opts["on_thinking"](p)
        if deltas and callable(opts.get("on_delta")):
            for p in deltas:
                opts["on_delta"](p)
        return next(it)
    chat.vistos = vistos
    return chat


def call(name, **a):
    return {"name": name, "arguments": a}


# ── (2)(3) intención ───────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("texto,kind", [
    ("¿Qué es un transformer?", "answer"),
    ("explica la diferencia entre TCP y UDP", "answer"),
    ("¿cómo creo un archivo csv con pandas?", "answer"),
    ("dame el código de un bubble sort en el chat", "answer"),
    ("hazlo sin crear ningún archivo", "answer"),
    ("what is docker?", "answer"),
    ("créame un archivo html con un portfolio", "create_file"),
    ("hazme una página web de portfolio", "create_file"),
    ("¿me puedes crear un documento word con mi CV?", "create_file"),
    ("escribe un script en python que ordene una lista y guárdalo", "create_file"),
    ("write a python script that sorts a list", "create_file"),
    ("crea'm un fitxer amb la llista", "create_file"),
    ("edita el archivo index.html y cambia el título", "edit_file"),
    ("arregla el bug de login.py", "edit_file"),
    ("hola", "open"),
    ("explícame cómo crear un archivo HTML", "answer"),
    ("¿Puedes explicarme cómo guardar un archivo CSV?", "answer"),
    ("quiero una web descargable", "create_file"),
    ("hazme un resumen", "answer"),
    ("ayúdame a preparar una entrevista técnica", "answer"),
    ("hazme un resumen y guárdalo en informe.pdf", "create_file"),
])
def test_clasifica_la_intencion(texto, kind):
    assert ti.classify(texto).kind == kind


def test_una_consulta_no_recibe_herramientas_que_escriben():
    disponibles = {"read_file", "write_file", "edit_file", "create_document", "web_search", "memory_write", "update_plan"}
    only = ti.restrict_tools(ti.classify("¿qué es un LLM?"), None, disponibles)
    assert only is not None and not (only & ti.WRITE_TOOLS)
    assert {"read_file", "web_search", "memory_write", "update_plan"} <= only
    assert ti.restrict_tools(ti.classify("créame un archivo notas.md"), None, disponibles) is None   # crear: sin recorte
    assert ti.restrict_tools(ti.classify("¿qué es un LLM?"), set(), disponibles) == set()             # «solo chat» sigue sin nada


def test_capas_versionadas_y_plan_por_tipo():
    for kind in ti.KINDS:
        assert ti.system_layer(ti.Intent(kind)), kind
        plan = ti.plan_for(kind)
        assert plan and all(p["key"].startswith(f"intent.step.{kind}.") and p["status"] == "pending" for p in plan)
    ev = ti.classify("créame un archivo notas.md").as_event()
    assert ev["type"] == "intent" and ev["kind"] == "create_file" and len(ev["plan"]) == 5


def test_pidio_archivo_y_respondio_con_codigo_se_le_pide_crearlo(ws):
    """(3) el código en el chat no cuenta como archivo: un aviso y lo crea."""
    chat = guion(ModelReply("```text\nHola\n```"),
                 ModelReply("", [call("write_file", path="notas.txt", content="Hola")]),
                 ModelReply("He creado notas.txt."))
    ctx = ToolContext(ws, extra={"task_intent": ti.classify("créame un archivo notas.txt con un hola")})
    r = asyncio.run(AgentLoop(default_registry(), chat, ctx).run([{"role": "user", "content": "créame un archivo notas.txt con un hola"}]))
    assert ws.read("notas.txt") == "Hola" and r.text == "He creado notas.txt." and len(chat.vistos) == 3
    assert "ARCHIVO" in chat.vistos[1][-1]["content"]


def test_el_aviso_de_archivo_es_una_sola_vez(ws):
    chat = guion(ModelReply("Aquí tienes el código."), ModelReply("De verdad, aquí está el código."))
    ctx = ToolContext(ws, extra={"task_intent": ti.Intent("create_file", 0.9)})
    r = asyncio.run(AgentLoop(default_registry(), chat, ctx).run([{"role": "user", "content": "crea un archivo"}]))
    assert r.text.startswith("No se ha confirmado") and len(chat.vistos) == 2


def test_una_pregunta_no_dispara_el_aviso(ws):
    chat = guion(ModelReply("Un transformer es una arquitectura de red neuronal."))
    ctx = ToolContext(ws, extra={"task_intent": ti.classify("¿qué es un transformer?")})
    r = asyncio.run(AgentLoop(default_registry(), chat, ctx).run([{"role": "user", "content": "¿qué es un transformer?"}]))
    assert len(chat.vistos) == 1 and r.text.startswith("Un transformer")


def test_sin_herramientas_de_escritura_no_se_pide_archivo():
    assert ti.finish_nudge(ti.Intent("create_file"), [], available=["read_file"]) == ""
    assert ti.finish_nudge(ti.Intent("create_file"), [{"type": "tool", "name": "write_file", "ok": True}]) == ""
    assert ti.finish_nudge(ti.Intent("create_file"), [{"type": "tool", "name": "write_file", "ok": False}])


def test_herramienta_de_escritura_oculta_no_se_ejecuta_en_una_consulta(ws):
    """(2) aunque el modelo la pida, una herramienta retirada no escribe nada."""
    only = ti.restrict_tools(ti.classify("¿qué hora es en Tokio?"), None, default_registry().names())
    chat = guion(ModelReply("", [call("write_file", path="x.txt", content="no")]), ModelReply("Son las 9."))
    asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws), only_tools=only).run([{"role": "user", "content": "¿qué hora es en Tokio?"}]))
    assert not (ws.root / "x.txt").exists()


# ── (1) progreso en vivo ───────────────────────────────────────────────────────────────────────────────────────────────────
def test_fase_pensando_antes_del_primer_token_y_razonamiento_en_vivo(ws):
    evs = []
    chat = guion(ModelReply("Respuesta."), deltas=["Respuesta."], thinking=["Veamos", " qué piden"])
    asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws), on_event=evs.append).run([{"role": "user", "content": "hola"}]))
    tipos = [e["type"] for e in evs]
    assert tipos.index("phase") < tipos.index("thinking_delta") < tipos.index("thinking_done") < tipos.index("assistant_delta")
    fases = [e["phase"] for e in evs if e["type"] == "phase"]
    assert fases[:2] == ["thinking", "writing"]
    assert "".join(e["text"] for e in evs if e["type"] == "thinking_delta") == "Veamos qué piden"


def test_think_en_el_texto_va_al_bloque_pensando_y_no_a_la_respuesta(ws):
    evs = []
    chat = guion(ModelReply("<think>calculo</think>Son 4."), deltas=["<think>calc", "ulo</think>Son 4."])
    asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws), on_event=evs.append).run([{"role": "user", "content": "2+2"}]))
    assert "".join(e["text"] for e in evs if e["type"] == "thinking_delta") == "calculo"
    assert "".join(e["text"] for e in evs if e["type"] == "assistant_delta") == "Son 4."


def test_fase_herramienta_antes_del_resultado(ws):
    evs = []
    (ws.root / "a.txt").write_text("hola")
    chat = guion(ModelReply("", [call("read_file", path="a.txt")]), ModelReply("Dice hola."), deltas=[])
    asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws), on_event=evs.append).run([{"role": "user", "content": "lee a.txt"}]))
    i_fase = next(i for i, e in enumerate(evs) if e["type"] == "phase" and e.get("phase") == "tool")
    i_fin = next(i for i, e in enumerate(evs) if e["type"] == "tool")
    assert i_fase < i_fin


def test_los_eventos_en_vivo_no_entran_en_el_registro(ws):
    chat = guion(ModelReply("ok"), deltas=["ok"], thinking=["secreto"])
    loop = AgentLoop(default_registry(), chat, ToolContext(ws), on_event=lambda e: None)
    asyncio.run(loop.run([{"role": "user", "content": "hola"}]))
    assert not any(e.get("type") in ("thinking_delta", "thinking_done", "phase") for e in loop.events)


def test_think_text():
    assert _think_text("a<think>x</think>b<think>y") == "x\ny"
    assert _think_text("sin nada") == ""


# ── rutas: eventos de intención y propuesta de plugin antes de empezar ─────────────────────────────────────────────────────
def test_la_ruta_anuncia_intencion_y_respeta_la_pregunta_previa():
    import inspect

    from app.routes import agent as ra
    src = inspect.getsource(ra.start_job_body)
    assert '"phase", "phase": "understanding"' in src and "_intent.as_event()" in src
    assert 'body.get("install_preflight")' in src                     # la interfaz ya preguntó antes: no se repite al final
    assert "restrict_tools(_intent" in src


# ── (4) la ventana de escritorio nunca queda atrapada en un archivo ────────────────────────────────────────────────────────
def test_barra_volver_solo_fuera_de_la_interfaz_y_con_salida():
    from pathlib import Path

    from app.desktop.back_bar import script_barra_volver
    js = script_barra_volver()
    assert "p.startsWith('/api/')" in js and "history.back()" in js and "location.replace('/')" in js
    assert "Escape" in js and "Volver a Andromeda" in js and "Back to Andromeda" in js
    src = (Path(__file__).resolve().parents[1] / "desktop.py").read_text(encoding="utf-8")
    assert "window.events.loaded += _on_loaded" in src


def test_tarjeta_de_archivo_sin_enlaces_que_naveguen():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "frontend/src/components/AgentSteps.jsx").read_text(encoding="utf-8")
    tarjeta = src[src.index("function OutputCards"):src.index("function SubagentCards")]
    assert "download=1" not in tarjeta and "<FileCard file={o}" in tarjeta
    card = (Path(__file__).resolve().parents[1] / "frontend/src/components/FileCard.jsx").read_text(encoding="utf-8")
    assert "openOutput(" in card and "downloadOutput(" in card and "download=1" not in card


def test_codigo_no_se_publica_como_entrega(ws):
    chat = guion(ModelReply("```html\n<html/>\n```"), ModelReply("```html\n<html/>\n```"))
    ctx = ToolContext(ws, extra={"task_intent": ti.classify("crea una web")})
    r = asyncio.run(AgentLoop(default_registry(), chat, ctx).run([{"role": "user", "content": "crea una web"}]))
    assert "No se ha confirmado" in r.text and "<html" not in r.text


def test_destino_solicitado_se_comprueba_en_disco(ws):
    intent = ti.classify('crea el archivo "Plan final.md"')
    events = [{"type": "output_created", "path": "borrador.md"}]
    ws.write("borrador.md", "resumen")
    assert not ti.file_created(events, intent, ws)
    events.append({"type": "output_created", "path": "Plan final.md"})
    assert not ti.file_created(events, intent, ws)
    ws.write("Plan final.md", "Documento final")
    assert ti.file_created(events, ti.from_extra({"task_intent": intent.as_dict()}), ws)


def test_archivo_equivocado_activa_reintento(ws):
    ctx = ToolContext(ws, extra={"task_intent": ti.classify("crea una web")})
    chat = guion(ModelReply("", [call("write_file", path="estilo.css", content="body{}")]),
                 ModelReply("Listo"), ModelReply("", [call("write_file", path="index.html", content="<h1>Hola</h1>")]),
                 ModelReply("Página guardada."), ModelReply("Página guardada."))  # revisión del HTML mínimo
    r = asyncio.run(AgentLoop(default_registry(), chat, ctx).run([{"role": "user", "content": "crea una web"}]))
    assert ws.exists("index.html") and r.text == "Página guardada."
    assert "html" in chat.vistos[2][-1]["content"]



def test_recupera_html_completo_por_la_herramienta_de_archivos(ws):
    prompt = "Créame una página web en HTML"
    html = '<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Hola</title></head><body><h1>Hola</h1></body></html>'
    chat = guion(ModelReply(f"```html\n{html}\n```"), ModelReply("Guardé index.html."))
    ctx = ToolContext(ws, extra={"task_intent": ti.classify(prompt)})
    result = asyncio.run(AgentLoop(default_registry(), chat, ctx).run([{"role": "user", "content": prompt}]))
    assert ws.read("index.html") == html + "\n"
    assert any(e.get("name") == "write_file" and e.get("ok") for e in result.events)
    assert any(e.get("type") == "output_created" and e.get("path") == "index.html" for e in result.events)


def test_recuperacion_html_omite_respuestas_parciales_o_con_mas_de_un_bloque():
    intent = ti.classify("Créame una página web HTML")
    assert ti.recover_html(intent, "```html\n<html>") is None
    assert ti.recover_html(intent, "```html\n<html>\n```") is None
    assert ti.recover_html(intent, "```html\n<html></html>\n```\n```css\np{}\n```") is None


def test_enrutado_de_intencion_chat():
    from app import create_app
    from fastapi.testclient import TestClient

    client = TestClient(create_app())
    assert client.post("/api/chat/intent", json={"prompt": "Crea una página web HTML"}).json()["kind"] == "create_file"
    assert client.post("/api/chat/intent", json={"prompt": "Explica cómo hacer una página HTML"}).json()["kind"] == "answer"
