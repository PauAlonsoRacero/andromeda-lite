"""CC-05: subagentes definidos como archivos Markdown del proyecto/usuario: validación estricta, lista blanca, tope de turnos,
confianza de carpeta y nunca más herramientas que el padre. Un subagente de solo lectura no escribe aunque el modelo lo intente."""
import asyncio
import json

import pytest

from app.agent import subagent_files as sf
from app.agent import subagent_tool as stool
from app.agent import subagents as sa
from app.agent.loop import ModelReply
from app.agent.registry import build_registry
from app.agent.tools import ToolContext
from app.core.workspace import Workspace

OK = """---
name: revisor
description: Revisa un archivo sin tocarlo.
tools: [read_file, list_dir, write_file, edit_file]
disallowedTools: [list_dir]
model: inherit
maxTurns: 3
role: reviewer
---
Revisa el archivo y responde SOLO JSON {"summary": "...", "citations": []}.
"""


@pytest.fixture
def proy(tmp_path):
    root = tmp_path / "p"
    (root / ".andromeda" / "agents").mkdir(parents=True)
    (root / "a.txt").write_text("original", encoding="utf-8")
    return root


def _w(root, name, text):
    f = root / ".andromeda" / "agents" / f"{name}.md"
    f.write_text(text, encoding="utf-8")
    return f


def _ok(root, datos, name):
    """La persona aprueba lo que ha visto de ese perfil (piden más que leer: sin esto quedan pendientes)."""
    from app.harness import project_agents as pa
    datos.mkdir(exist_ok=True)
    pa.approve(datos, root, name, pa._sha(pa._file(root, name)))


def test_valido_se_carga_y_resta_vetadas(proy, tmp_path):
    _w(proy, "revisor", OK)
    assert [p["name"] for p in sf.discover(proy, tmp_path / "datos", trusted=True)["pending"]] == ["revisor"]
    _ok(proy, tmp_path / "datos", "revisor")
    r = sf.discover(proy, tmp_path / "datos", trusted=True)
    s = r["profiles"]["revisor"]
    assert r["errors"] == [] and s.source == "project" and s.max_iter == 3 and s.role == "reviewer" and s.writes is False
    assert s.tools == ["read_file", "write_file", "edit_file"] and s.disallowed == ["list_dir"]


@pytest.mark.parametrize("cambio,frag", [
    ("hooks: {PreToolUse: x}", "hooks"), ("skills: [a]", "skills"), ("bogus: 1", "desconocida"), ("permissionMode: bypassPermissions", "permissionMode"),
    ("model: llama3:70b", "generación local"), ("maxTurns: 99", "maxTurns"), ("maxTurns: 0", "maxTurns"), ("role: lead", "role"),
    ("isolation: copy", "worker"), ("isolation: host", "isolation"), ("max_output_tokens: 99999", "max_output_tokens"),
])
def test_validacion_estricta_rechaza_el_archivo_entero(proy, tmp_path, cambio, frag):
    _w(proy, "malo", OK.replace("name: revisor", "name: malo").replace("model: inherit\n", cambio + "\n") if cambio.startswith("model") else
       OK.replace("name: revisor", "name: malo").replace("---\nRevisa", cambio + "\n---\nRevisa"))
    r = sf.discover(proy, tmp_path / "d", trusted=True)
    assert "malo" not in r["profiles"] and frag in r["errors"][0]["error"]


def test_nombre_distinto_del_archivo_vacio_sin_tools_y_reservado(proy, tmp_path):
    _w(proy, "otro", OK)                                                       # name: revisor ≠ otro
    _w(proy, "vacio", OK.replace("revisor", "vacio").split("---\n")[0] + "---\n" + OK.split("---\n")[1].replace("revisor", "vacio") + "---\n")
    _w(proy, "sintools", OK.replace("revisor", "sintools").replace("tools: [read_file, list_dir, write_file, edit_file]\n", ""))
    _w(proy, "lector", OK.replace("revisor", "lector"))
    r = sf.discover(proy, tmp_path / "d", trusted=True)
    assert r["profiles"] == {} and len(r["errors"]) == 4


def test_carpeta_sin_confianza_no_ofrece_perfiles_del_proyecto_pero_si_del_usuario(proy, tmp_path):
    _w(proy, "revisor", OK)
    datos = tmp_path / "datos"; (datos / "agents").mkdir(parents=True)
    (datos / "agents" / "personal.md").write_text(OK.replace("revisor", "personal"), encoding="utf-8")
    _ok(proy, datos, "revisor")
    r = sf.discover(proy, datos, trusted=False)
    assert set(r["profiles"]) == {"personal"} and r["skipped_untrusted"] and r["profiles"]["personal"].source == "user"
    assert set(stool.available_profiles(datos, root=proy, trusted=True)) >= {"revisor", "personal", "explorador"}
    assert "revisor" not in stool.available_profiles(datos, root=proy, trusted=False)


def test_prioridad_integrado_proyecto_usuario_y_enlaces_y_tamano(proy, tmp_path):
    _w(proy, "explorador", OK.replace("revisor", "explorador"))               # no sustituye al integrado
    datos = tmp_path / "datos"; (datos / "agents").mkdir(parents=True)
    (datos / "agents" / "revisor.md").write_text(OK, encoding="utf-8")
    _w(proy, "revisor", OK.replace("maxTurns: 3", "maxTurns: 5"))
    _ok(proy, datos, "revisor")
    big = proy / ".andromeda" / "agents" / "grande.md"; big.write_text(OK.replace("revisor", "grande") + "x" * 20000)
    (proy / ".andromeda" / "agents" / "enlace.md").symlink_to(proy / "a.txt")
    perfiles = stool.available_profiles(datos, root=proy, trusted=True)
    assert perfiles["explorador"].source == "builtin" and perfiles["revisor"].max_iter == 5 and perfiles["revisor"].source == "project"
    r = sf.discover(proy, datos, trusted=True, builtin=sa.load())
    msgs = " | ".join(e["error"] for e in r["errors"])
    assert "KiB" in msgs and "enlaces" in msgs and "mayor prioridad" in msgs


def test_solo_lectura_no_escribe_aunque_el_modelo_lo_intente_y_nunca_supera_al_padre(proy, tmp_path):
    _w(proy, "revisor", OK)                                                    # declara write_file y edit_file: se recortan
    _ok(proy, tmp_path / "d", "revisor")
    specs = sf.discover(proy, tmp_path / "d", trusted=True)["profiles"]
    reg = build_registry(patch=False, web=False, documents=False, memory=False, cli=False)
    ctx = ToolContext(Workspace(proy))
    efectivas = sa.allowed_tools(specs["revisor"], reg)
    assert efectivas == {"read_file"}                                          # ⊆ padre ∩ solo lectura; list_dir vetada
    assert sf.describe(specs["revisor"], reg)["dropped_tools"] == ["edit_file", "write_file"]
    it = iter([ModelReply("", [{"name": "write_file", "arguments": {"path": "a.txt", "content": "PISADO"}}]),
               ModelReply("", [{"name": "write_file", "arguments": {"path": "nuevo.txt", "content": "x"}}]),
               ModelReply(json.dumps({"summary": "hecho", "citations": []}))])

    async def chat(messages, opts):
        return next(it)
    out = asyncio.run(sa.run_subagent("revisor", "revisa a.txt", {}, registry=reg, chat=chat, ctx=ctx, specs=specs, budget=sa.Budget()))
    assert (proy / "a.txt").read_text() == "original" and not (proy / "nuevo.txt").exists()
    assert out["name"] == "revisor"


def test_tope_de_turnos_se_respeta(proy, tmp_path):
    _w(proy, "revisor", OK)
    _ok(proy, tmp_path / "d", "revisor")
    specs = sf.discover(proy, tmp_path / "d", trusted=True)["profiles"]
    reg = build_registry(patch=False, web=False, documents=False, memory=False, cli=False)
    llamadas = []

    async def chat(messages, opts):
        llamadas.append(1)
        return ModelReply("", [{"name": "read_file", "arguments": {"path": "a.txt"}}])      # nunca termina
    out = asyncio.run(sa.run_subagent("revisor", "x", {}, registry=reg, chat=chat, ctx=ToolContext(Workspace(proy)), specs=specs, budget=sa.Budget()))
    assert len(llamadas) <= 4 and out["stop"]                                                  # maxTurns: 3 (+ cierre)


def test_isolation_copy_worker_escribe_solo_en_copia_y_solo_en_code(proy, tmp_path):
    _w(proy, "editor2", OK.replace("revisor", "editor2").replace("role: reviewer", "role: worker\nisolation: copy")
       .replace("tools: [read_file, list_dir, write_file, edit_file]", "tools: [read_file, write_file, edit_file]").replace("disallowedTools: [list_dir]\n", ""))
    _ok(proy, tmp_path / "d", "editor2")
    specs = sf.discover(proy, tmp_path / "d", trusted=True)["profiles"]
    assert specs["editor2"].writes is True
    assert "editor2" not in stool.available_profiles(tmp_path / "d", root=proy, trusted=True)               # fuera de Code no se ofrece
    assert "editor2" in stool.available_profiles(tmp_path / "d", root=proy, trusted=True, code=True)
