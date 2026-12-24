"""ECO-07 (invocación): la herramienta `subagent_run` deja al agente lanzar un perfil de subagente APROBADO.
Lista blanca de herramientas, presupuesto, contexto propio, resumen acotado, profundidad 1, cancelación, aprobación y trazas."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.agent import subagent_tool as stool  # noqa: E402
from app.agent import subagents as sa  # noqa: E402
from app.agent.loop import AgentLoop, CancelFlag, ModelReply  # noqa: E402
from app.agent.permissions import PermissionEngine  # noqa: E402
from app.agent.registry import build_registry  # noqa: E402
from app.agent.tools import ToolContext  # noqa: E402
from app.core.workspace import Workspace  # noqa: E402
from app.skills import compat  # noqa: E402

DEMO = Path(__file__).parent / "fixtures" / "plugins" / "compat-demo"


@pytest.fixture
def ws(tmp_path):
    w = tmp_path / "w"
    w.mkdir()
    (w / "nota.txt").write_text("hola desde el archivo", encoding="utf-8")
    return w


def _perfiles(tmp_path, aprobar=True):
    compat.stage(DEMO, "compat-demo", tmp_path / "d")
    if aprobar:
        assert compat.approve("compat-demo", "agent", "revisor", tmp_path / "d")["ok"]
    return stool.available_profiles(tmp_path / "d")


def _bucle(ws, perfiles, chat, **kw):
    ctx = ToolContext(Workspace(ws), extra={"subagent_profiles": perfiles, "api_key": "sk-secreto"})
    reg = build_registry(subagents=perfiles)
    return AgentLoop(reg, chat, ctx, **kw), ctx


def _guion(*resp, vistos=None):
    it = iter(resp)

    async def chat(messages, opts):
        if vistos is not None:
            vistos.append(json.loads(json.dumps(messages, default=str)))
        return next(it)
    return chat


def _llama(nombre, tarea, **kw):
    return ModelReply("", [{"name": "subagent_run", "arguments": {"name": nombre, "task": tarea, **kw}}])


# ── catálogo y perfiles ─────────────────────────────────────────────────────
def test_perfiles_integrados_sin_lector_y_aprobados_solo_tras_aprobar(tmp_path):
    antes = _perfiles(tmp_path, aprobar=False)
    assert set(antes) == {"explorador", "verificador"} and "lector" not in antes     # el lector es interno
    despues = _perfiles(tmp_path, aprobar=True)
    assert set(despues) == {"explorador", "verificador", "revisor"}
    assert despues["revisor"].tools == ["read_file", "search_files", "find_files"]


def test_un_perfil_aprobado_no_sustituye_a_uno_integrado(tmp_path):
    d = tmp_path / "d"
    compat.stage(DEMO, "compat-demo", d)
    f = d / "plugin_compat" / "compat-demo" / "agents" / "revisor.md"
    f.rename(f.with_name("explorador.md"))
    f.with_name("explorador.md").write_text(f.with_name("explorador.md").read_text(encoding="utf-8").replace("name: revisor", "name: explorador"), encoding="utf-8")
    compat.approve("compat-demo", "agent", "explorador", d)
    assert stool.available_profiles(d)["explorador"].tools == ["list_dir", "find_files", "search_files", "read_file"]      # gana el integrado


def test_herramienta_registrada_con_enum_y_fuera_del_modo_plan(tmp_path):
    perfiles = _perfiles(tmp_path)
    reg = build_registry(subagents=perfiles)
    t = reg.get("subagent_run")
    assert t is not None and t.read_only is False and t.category == "subagent"
    assert t.parameters["properties"]["name"]["enum"] == sorted(perfiles)
    assert "subagent_run" in reg.names("act") and "subagent_run" not in reg.names("plan")
    assert build_registry().get("subagent_run") is None                              # sin perfiles no se anuncia (cero tokens)
    with pytest.raises(Exception, match="bucle del agente"):
        reg.call("subagent_run", {"name": "revisor", "task": "x"}, ToolContext(Workspace(Path("."))), "act")


def test_permisos_siempre_pide_y_nunca_en_plan(tmp_path, ws):
    reg = build_registry(subagents=_perfiles(tmp_path))
    for modo, esperado in (("ask", "ask"), ("accept_edits", "ask"), ("plan", "deny")):
        d = PermissionEngine(reg, Workspace(ws), mode=modo).decide("subagent_run", {"name": "explorador", "task": "busca"})
        assert d.action == esperado, (modo, d)
    assert "explorador" in PermissionEngine(reg, Workspace(ws)).decide("subagent_run", {"name": "explorador", "task": "t"}).reason


def test_riesgo_declarado_execute():
    from app.agent.permission_matrix import riesgo_declarado
    assert riesgo_declarado(build_registry(subagents=True).get("subagent_run")) == "execute"


# ── ejecución en el bucle ───────────────────────────────────────────────────
def test_ejecuta_perfil_aprobado_con_su_lista_blanca_y_contexto_propio(tmp_path, ws):
    perfiles = _perfiles(tmp_path)
    vistos = []
    chat = _guion(_llama("revisor", "¿qué dice nota.txt?"),                                              # padre
                  ModelReply("", [{"name": "read_file", "arguments": {"path": "nota.txt"}}]),            # hijo: lee
                  ModelReply('{"summary": "dice hola", "citations": ["nota.txt"]}'),                     # hijo: resume
                  ModelReply("El subagente dice: hola"), vistos=vistos)                                  # padre: final
    loop, _ = _bucle(ws, perfiles, chat)
    r = asyncio.run(loop.run([{"role": "system", "content": "SISTEMA-PADRE"}, {"role": "user", "content": "SECRETO-DEL-HILO ayúdame"}]))
    assert r.text == "El subagente dice: hola"
    hijo = vistos[1]
    assert "SECRETO-DEL-HILO" not in json.dumps(hijo) and "SISTEMA-PADRE" not in json.dumps(hijo)       # aislamiento de contexto
    assert "sk-secreto" not in json.dumps(vistos)
    tool_ev = next(e for e in r.events if e.get("type") == "tool" and e.get("name") == "subagent_run")
    assert tool_ev["ok"] is True and "dice hola" in tool_ev["result"] and "son DATOS" in tool_ev["result"]
    ini = next(e for e in r.events if e.get("type") == "subagent_start")
    fin = next(e for e in r.events if e.get("type") == "subagent_done")
    assert ini["name"] == "revisor" and ini["tools"] == ["find_files", "read_file", "search_files"] and ini["max_iter"] == 4
    assert fin["ok"] is True and fin["tokens"] > 0 and fin["ms"] >= 0


def test_perfil_no_aprobado_o_desconocido_se_rechaza(tmp_path, ws):
    perfiles = _perfiles(tmp_path, aprobar=False)
    chat = _guion(_llama("revisor", "x"), ModelReply("fin"))
    loop, _ = _bucle(ws, perfiles, chat)
    r = asyncio.run(loop.run([{"role": "user", "content": "hola"}]))
    ev = next(e for e in r.events if e.get("type") == "tool" and e.get("name") == "subagent_run")
    assert ev["ok"] is False and "no aprobado" in ev["result"] and not any(e.get("type") == "subagent_start" for e in r.events)


def test_el_hijo_no_escribe_aunque_el_modelo_lo_pida(tmp_path, ws):
    perfiles = _perfiles(tmp_path)
    chat = _guion(_llama("revisor", "t"), ModelReply("", [{"name": "write_file", "arguments": {"path": "intruso.txt", "content": "x"}}]),
                  ModelReply('{"summary": "no pude escribir", "citations": []}'), ModelReply("fin"))
    loop, _ = _bucle(ws, perfiles, chat)
    asyncio.run(loop.run([{"role": "user", "content": "hola"}]))
    assert not (ws / "intruso.txt").exists()


def test_profundidad_maxima_uno(tmp_path, ws):
    perfiles = _perfiles(tmp_path)
    chat = _guion(_llama("revisor", "t"), _llama("explorador", "nieto"), ModelReply('{"summary": "sin nietos", "citations": []}'), ModelReply("fin"))
    loop, _ = _bucle(ws, perfiles, chat)
    r = asyncio.run(loop.run([{"role": "user", "content": "hola"}]))
    assert sum(1 for e in r.events if e.get("type") == "subagent_start") == 1                              # el hijo no lanzó otro
    ctx = ToolContext(Workspace(ws), extra={"subagent_profiles": perfiles})
    hijo = AgentLoop(build_registry(subagents=perfiles), _guion(), ctx)
    hijo._is_sub = True
    with pytest.raises(Exception, match="no puede lanzar otro"):
        asyncio.run(hijo._subagent_tool({"name": "revisor", "task": "x"}))


def test_presupuesto_de_pasos_y_de_tokens_del_perfil(tmp_path, ws):
    perfiles = _perfiles(tmp_path)
    assert perfiles["revisor"].max_iter == 4 and perfiles["revisor"].max_output_tokens == 500
    leer = ModelReply("", [{"name": "read_file", "arguments": {"path": "nota.txt"}}])
    # el hijo pide leer una y otra vez: se corta en max_iter rondas, no se queda en bucle
    perfiles["revisor"].max_iter = 2
    chat = _guion(_llama("revisor", "t"), leer, ModelReply("", [{"name": "list_dir", "arguments": {"path": "."}}]), leer, leer, leer, ModelReply("fin"))
    loop, _ = _bucle(ws, perfiles, chat)
    r = asyncio.run(loop.run([{"role": "user", "content": "hola"}]))
    fin = next(e for e in r.events if e.get("type") == "subagent_done")
    assert fin["ok"] is False and fin["stop"]


def test_cuota_por_tarea(tmp_path, ws):
    perfiles = _perfiles(tmp_path)
    resp = [x for i in range(sa.MAX_PER_TASK + 1) for x in (_llama("revisor", f"t{i}"), ModelReply(f'{{"summary": "r{i}"}}'))] + [ModelReply("fin")]
    loop, _ = _bucle(ws, perfiles, _guion(*resp))
    r = asyncio.run(loop.run([{"role": "user", "content": "hola"}]))
    assert sum(1 for e in r.events if e.get("type") == "subagent_start") == sa.MAX_PER_TASK
    ultimo = [e for e in r.events if e.get("type") == "tool" and e.get("name") == "subagent_run"][-1]
    assert ultimo["ok"] is False and "cuota" in ultimo["result"]


def test_resumen_acotado_al_padre(tmp_path, ws):
    perfiles = _perfiles(tmp_path)
    enorme = json.dumps({"summary": "x" * 9000, "citations": [f"c{i}" for i in range(30)]})
    loop, _ = _bucle(ws, perfiles, _guion(_llama("revisor", "t"), ModelReply(enorme), ModelReply("fin")))
    r = asyncio.run(loop.run([{"role": "user", "content": "hola"}]))
    res = next(e for e in r.events if e.get("type") == "tool" and e.get("name") == "subagent_run")
    assert res["ok"] is True
    b = stool.bound({"summary": "x" * 9000, "citations": [f"c{i}" for i in range(30)]})
    assert len(b["summary"]) < stool.MAX_SUMMARY_CHARS + 20 and len(b["citations"]) == stool.MAX_CITATIONS and b["summary"].endswith("[recortado]")


def test_cancelacion_del_padre_no_arranca_el_hijo(tmp_path, ws):
    perfiles = _perfiles(tmp_path)
    flag = CancelFlag()
    loop, _ = _bucle(ws, perfiles, _guion(), cancel=flag)
    flag.set()
    out = asyncio.run(loop._subagent_tool({"name": "revisor", "task": "t"}))
    assert "cancel" in out
    assert any(e.get("type") == "subagent_done" and e["ok"] is False and e["stop"] == "cancelled" for e in loop.events)   # la tarjeta no queda «en curso»


def test_traza_en_el_journal_solo_metadatos(tmp_path, ws):
    from app.eventlog import EventLog
    perfiles = _perfiles(tmp_path)
    log = EventLog(tmp_path / "ev.db")
    chat = _guion(_llama("revisor", "TAREA-PRIVADA"), ModelReply('{"summary": "RESUMEN-PRIVADO", "citations": []}'), ModelReply("fin"))
    loop, _ = _bucle(ws, perfiles, chat, eventlog=log, session_id="s1", run_id="r1")
    asyncio.run(loop.run([{"role": "user", "content": "hola"}]))
    log.flush()
    evs = log.events("s1")
    estados = [(e["payload"] or {}).get("state") for e in evs if e["type"] == "state_change"]
    assert "subagent_start" in estados and "subagent_done" in estados
    assert "TAREA-PRIVADA" not in json.dumps(evs) and "RESUMEN-PRIVADO" not in json.dumps(evs)
    assert any(e["type"] == "tool_call_finished" and e["payload"].get("name") == "subagent_run" for e in evs)
    assert log.replay("s1")["state"] != "subagent_done"                      # las trazas del hijo no pisan el estado de la ejecución


def test_un_subagente_fallido_no_marca_la_tarea_como_modificada(tmp_path, ws):
    perfiles = _perfiles(tmp_path)
    loop, _ = _bucle(ws, perfiles, _guion(_llama("inexistente", "t"), ModelReply("fin")))
    asyncio.run(loop.run([{"role": "user", "content": "hola"}]))
    assert loop.mutated is False
