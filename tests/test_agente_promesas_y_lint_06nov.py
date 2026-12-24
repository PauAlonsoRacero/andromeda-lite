"""Registro de Pau (06/11/2026) con gemma3:27b:
1) el agente respondía «Estoy reescribiendo… te notificaré» sin llamar a herramientas y el trabajo acababa sin hacer nada;
2) terminaba con AVISOS DE CALIDAD sin corregir y edit_file no volvía a revisar el archivo;
3) el index.html tenía un error de sintaxis JS (`…" ) que dejaba muertos todos los botones y el linter no miraba el JS."""
import asyncio
from pathlib import Path

import pytest

from app.agent.lint import _js_scan, js_problemas, lint_file
from app.agent.loop import AgentLoop, ModelReply, promete_sin_hacer
from app.agent.tools import ToolContext, default_registry
from app.core.workspace import Workspace


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    w = Workspace(root=root.resolve())
    w.checkpoint = w.versions.begin("c", "turno", "agente")
    return w


def guion(*replies):
    vistos, it = [], iter(replies)

    async def chat(messages, opts):
        vistos.append(list(messages))
        return next(it)
    chat.vistos = vistos
    return chat


def call(name, **a):
    return {"name": name, "arguments": a}


@pytest.mark.parametrize("t", [
    "He detectado varios errores. Estoy reescribiendo el HTML y CSS. Te notificaré cuando esté lista la nueva versión.",
    "Tienes razón. Lo reemplazaré con datos reales. Estoy actualizando /Users/x/index.html con el contenido definitivo.",
    "Voy a crear el archivo ahora mismo.",
    "I'll update the page and let you know.",
])
def test_detecta_promesas(t):
    assert promete_sin_hacer(t)


@pytest.mark.parametrize("t", [
    "He creado index.html con un carrito funcional. Si quieres, puedo añadir un modo oscuro.",
    "Listo: el archivo tiene 3 secciones y el script valida el formulario.",
    "391",
    "",
])
def test_no_confunde_respuestas_finales(t):
    assert not promete_sin_hacer(t)


def test_promesa_sin_herramientas_devuelve_el_turno_una_vez(ws):
    chat = guion(ModelReply("Estoy reescribiendo la página. Te notificaré cuando esté lista."),
                 ModelReply("", [call("write_file", path="n.txt", content="hola")]),
                 ModelReply("He escrito n.txt."))
    r = asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws)).run([{"role": "user", "content": "mejora la web"}]))
    assert ws.read("n.txt") == "hola" and r.text == "He escrito n.txt." and len(chat.vistos) == 3
    assert "No hay segundo plano" in chat.vistos[1][-1]["content"]


def test_solo_un_aviso_de_promesa(ws):
    chat = guion(ModelReply("Voy a crear el archivo."), ModelReply("Voy a crear el archivo, de verdad."))
    r = asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws)).run([{"role": "user", "content": "x"}]))
    assert r.text == "Voy a crear el archivo, de verdad." and len(chat.vistos) == 2


HTML_MALO = ("<!DOCTYPE html><html lang=\"es\"><head><meta name=\"viewport\" content=\"width=device-width\"><title>t</title></head>"
             "<body><header></header><main><button>Añadir</button></main><script>\nconst x = `a ${b}\";\n</script></body></html>")


def test_lint_avisa_del_js_roto():
    avisos = lint_file(Path("/tmp/no/index.html"), HTML_MALO)
    assert any("JavaScript" in a for a in avisos)


@pytest.mark.parametrize("code,malo", [
    ("const a = `x ${b + `y ${c}`} z`; const r = /\"[a-z]\"/g; const d = 4 / 2;", False),
    ("function f(){ return /a\\/b/.test(s) }", False),
    ("listItem.textContent = `${item.name} - $${item.price}\";\nfoo();", True),
    ("var s = 'hola;\nvar t = 1;", True),
    ("function f(){ if (x) { return 1 }", True),
])
def test_analizador_js_propio(code, malo):
    assert bool(_js_scan(code)) is malo
    assert bool(js_problemas(code)) is malo                  # con node si existe, si no el propio


def test_termina_con_avisos_y_se_le_pide_corregir_una_vez(ws):
    chat = guion(ModelReply("", [call("write_file", path="i.html", content=HTML_MALO)]),
                 ModelReply("Listo."),                                             # quiere terminar con avisos pendientes
                 ModelReply("", [call("edit_file", path="i.html", find="`a ${b}\";", replace="`a ${b}`;")]),
                 ModelReply("Corregido."))
    r = asyncio.run(AgentLoop(default_registry(), chat, ToolContext(ws)).run([{"role": "user", "content": "web"}]))
    assert r.text == "Corregido." and len(chat.vistos) == 4
    assert "AVISOS DE CALIDAD sin corregir" in chat.vistos[2][-1]["content"]
    assert "`a ${b}`;" in ws.read("i.html")


def test_diagnostico_incluye_cola_de_ollama(tmp_path, monkeypatch):
    from app.routes.diagnostics import _cola_ollama
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    assert _cola_ollama() == ""
    (tmp_path / "ollama-serve.log").write_text("\n".join(f"linea {i}" for i in range(500)) + "\nError: llama runner process has terminated\n")
    t = _cola_ollama(lineas=50)
    assert "OLLAMA (últimas 50 líneas" in t and "llama runner process has terminated" in t and "linea 400" not in t
