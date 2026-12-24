"""§4.2 — registro de herramientas, bucle agéntico (3 modos), modo Plan, trabajos, capacidades."""
import asyncio
import time

import pytest

from app.agent import capabilities as caps_mod
from app.agent.loop import AgentLoop, CancelFlag, ModelReply, approved_plan_messages, parse_structured, parse_text
from app.agent.tools import ToolContext, ToolError, default_registry
from app.core.workspace import Workspace


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    w = Workspace(root=root.resolve())
    w.checkpoint = w.versions.begin("c", "turno", "agente")
    return w


def guion(*replies):
    """Modelo falso: devuelve las respuestas en orden y registra lo que recibió."""
    vistos = []
    it = iter(replies)

    async def chat(messages, opts):
        vistos.append((list(messages), dict(opts)))
        return next(it)
    chat.vistos = vistos
    return chat


def run(loop, msgs=None):
    return asyncio.run(loop.run(msgs or [{"role": "user", "content": "haz algo"}]))


def call(name, **args):
    return {"name": name, "arguments": args}


# ── herramientas ────────────────────────────────────────────────────────────
def test_read_file_numera_lineas_y_pagina(ws):
    ws.write("a.txt", "\n".join(f"l{i}" for i in range(1, 11)))
    reg, ctx = default_registry(), ToolContext(ws)
    out = reg.call("read_file", {"path": "a.txt", "offset": 3, "limit": 2}, ctx)
    assert "\n3\tl3\n4\tl4" in "\n" + out and "     3" not in out and "l5" not in out and "offset=5" in out
    with pytest.raises(ToolError, match="fuera de rango"):
        reg.call("read_file", {"path": "a.txt", "offset": 99}, ctx)


def test_edit_file_exacto_unico_o_all(ws):
    ws.write("a.txt", "uno dos uno")
    reg, ctx = default_registry(), ToolContext(ws)
    with pytest.raises(ToolError, match="2 veces"):
        reg.call("edit_file", {"path": "a.txt", "find": "uno", "replace": "X"}, ctx)
    with pytest.raises(ToolError, match="no se encontró"):
        reg.call("edit_file", {"path": "a.txt", "find": "zzz", "replace": "X"}, ctx)
    reg.call("edit_file", {"path": "a.txt", "find": "uno", "replace": "X", "all": True}, ctx)
    assert ws.read("a.txt") == "X dos X"


def test_busqueda_y_listado(ws):
    ws.write("src/a.py", "def saludar(): pass")
    ws.write("docs/b.md", "la factura de octubre del coche")
    ws.write("docs/c.md", "receta de pasta")
    reg, ctx = default_registry(), ToolContext(ws)
    assert reg.call("find_files", {"pattern": "*.md"}, ctx).split() == ["docs/b.md", "docs/c.md"]
    assert reg.call("search_files", {"query": "factura coche"}, ctx).startswith("docs/b.md")
    assert "src" in reg.call("list_dir", {}, ctx)
    assert not (ws.root / ".andromeda_unused.json").exists()


def test_copy_move_delete_y_errores(ws):
    ws.write("a.txt", "A")
    reg, ctx = default_registry(), ToolContext(ws)
    reg.call("copy", {"src": "a.txt", "dst": "b.txt"}, ctx)
    reg.call("move", {"src": "b.txt", "dst": "c.txt"}, ctx)
    assert ws.read("c.txt") == "A"
    assert "papelera" in reg.call("delete", {"path": "c.txt"}, ctx) and not (ws.root / "c.txt").exists()
    for args in ({"path": "../fuera"}, {"path": "/etc/passwd"}):
        with pytest.raises(ToolError):
            reg.call("read_file", args, ctx)
    with pytest.raises(ToolError, match="obligatorio"):
        reg.call("write_file", {"path": "x"}, ctx)
    with pytest.raises(ToolError, match="desconocida"):
        reg.call("rm_rf", {}, ctx)


# ── bucle ───────────────────────────────────────────────────────────────────
def test_nativo_escribe_y_devuelve_role_tool(ws):
    chat = guion(ModelReply("", [call("write_file", path="n.txt", content="hola")]), ModelReply("Hecho."))
    r = run(AgentLoop(default_registry(), chat, ToolContext(ws)))
    assert r.text == "Hecho." and r.rounds == 2 and ws.read("n.txt") == "hola"
    segunda = chat.vistos[1][0]
    assert segunda[-1]["role"] == "tool" and segunda[-1]["tool_name"] == "write_file"
    assert "tools" in chat.vistos[0][1] and "format" not in chat.vistos[0][1]


def test_loop_tool_guard_flag_off_sin_cambios(ws, monkeypatch):
    from app.agent import tool_guard
    monkeypatch.delenv("ANDROMEDA_TOOL_GUARD", raising=False)
    llamadas = {"n": 0}
    original = tool_guard.guard_inference

    async def espia(*a, **k):
        llamadas["n"] += 1
        return await original(*a, **k)
    monkeypatch.setattr(tool_guard, "guard_inference", espia)
    chat = guion(ModelReply("", [call("write_file", path="n.txt", content="hola")]), ModelReply("Hecho."))
    r = run(AgentLoop(default_registry(), chat, ToolContext(ws)))
    assert r.text == "Hecho." and r.rounds == 2 and ws.read("n.txt") == "hola"
    assert llamadas["n"] == 0


def test_loop_tool_guard_flag_on_usa_guard_inference(ws, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_TOOL_GUARD", "1")
    mal_formada = call("write_file", path="n.txt")                 # falta «content» (obligatorio)
    saneada = call("write_file", path="n.txt", content="hola")
    chat = guion(ModelReply("", [mal_formada]), ModelReply("", [saneada]), ModelReply("Hecho."))
    r = run(AgentLoop(default_registry(), chat, ToolContext(ws)))
    assert r.text == "Hecho." and ws.read("n.txt") == "hola"
    assert r.rounds == 2             # el reintento es interno a guard_inference: no cuenta como ronda del bucle
    assert len(chat.vistos) == 3     # 2 intentos internos de guard_inference + la ronda final de texto


def test_varias_llamadas_por_ronda_y_errores_vuelven_al_modelo(ws):
    chat = guion(ModelReply("", [call("write_file", path="a.txt", content="1"), call("read_file", path="no.txt"),
                                 call("write_file", path="b.txt", content="2")]), ModelReply("ok"))
    r = run(AgentLoop(default_registry(), chat, ToolContext(ws)))
    tools_msgs = [m for m in chat.vistos[1][0] if m["role"] == "tool"]
    assert len(tools_msgs) == 3 and tools_msgs[1]["content"].startswith("Error")
    assert ws.read("a.txt") == "1" and ws.read("b.txt") == "2" and r.text == "ok"


def test_maximo_de_rondas(ws):
    chat = guion(*[ModelReply("", [call("list_dir")]) for _ in range(5)])
    r = run(AgentLoop(default_registry(), chat, ToolContext(ws), max_rounds=3))
    assert r.hit_limit and r.rounds == 3 and len(chat.vistos) == 3


def test_think_se_quita_del_texto(ws):
    r = run(AgentLoop(default_registry(), guion(ModelReply("<think>pienso</think>Listo.")), ToolContext(ws)))
    assert r.text == "Listo."


def test_permiso_denegado_no_ejecuta(ws):
    chat = guion(ModelReply("", [call("write_file", path="x.txt", content="1")]), ModelReply("vale"))

    async def no(name, args):
        return False, "el usuario dijo que no"
    r = run(AgentLoop(default_registry(), chat, ToolContext(ws), authorize=no))
    assert not (ws.root / "x.txt").exists() and "no permitida" in chat.vistos[1][0][-1]["content"]
    assert any(e.get("ok") is False for e in r.events if e["type"] == "tool")


def test_cancelar_entre_llamadas_deja_estado_consistente(ws):
    flag = CancelFlag()
    chat = guion(ModelReply("", [call("write_file", path="a.txt", content="1"),
                                 call("write_file", path="b.txt", content="2")]))

    def ev(e):
        if e["type"] == "tool":
            flag.set()
    r = run(AgentLoop(default_registry(), chat, ToolContext(ws), on_event=ev, cancel=flag))
    assert r.cancelled and (ws.root / "a.txt").exists() and not (ws.root / "b.txt").exists()
    ws.versions.restore(ws.checkpoint)                     # el turno cancelado se puede deshacer
    assert not (ws.root / "a.txt").exists()


def test_cancelar_antes_de_empezar(ws):
    f = CancelFlag()
    f.set()
    r = run(AgentLoop(default_registry(), guion(), ToolContext(ws), cancel=f))
    assert r.cancelled and r.rounds == 0


def test_todo_el_turno_se_deshace_de_una_vez(ws):
    ws.write("v.txt", "original")
    ws.checkpoint = ws.versions.begin("c", "t2")
    chat = guion(ModelReply("", [call("edit_file", path="v.txt", find="original", replace="cambiado"),
                                 call("write_file", path="nuevo.txt", content="n")]), ModelReply("ok"))
    run(AgentLoop(default_registry(), chat, ToolContext(ws)))
    assert ws.read("v.txt") == "cambiado"
    assert not ws.versions.restore(ws.checkpoint)["conflicts"]
    assert ws.read("v.txt") == "original" and not (ws.root / "nuevo.txt").exists()


# ── modos ───────────────────────────────────────────────────────────────────
def test_modo_estructurado(ws):
    js = '{"message": "creo el archivo", "tool_calls": [{"name": "write_file", "arguments": {"path": "s.txt", "content": "z"}}]}'
    chat = guion(ModelReply(js), ModelReply('{"message": "listo", "tool_calls": []}'))
    r = run(AgentLoop(default_registry(), chat, ToolContext(ws), tool_mode="structured"))
    opts = chat.vistos[0][1]
    assert "tools" not in opts and opts["format"]["properties"]["tool_calls"]["items"]["properties"]["name"]["enum"]
    assert ws.read("s.txt") == "z" and r.text == "listo"
    assert chat.vistos[1][0][-1]["role"] == "user"        # sin role tool fuera del modo nativo


def test_estructurado_json_roto_es_texto_final(ws):
    assert parse_structured("no soy json").content == "no soy json"
    assert parse_structured("[1,2]").tool_calls == []


def test_modo_texto_protocolo_andromeda(ws):
    txt = 'Creo el archivo.\n```andromeda:write path="t/x.txt"\ncontenido\n```\n'
    assert parse_text(txt).tool_calls == [call("write_file", path="t/x.txt", content="contenido")]
    chat = guion(ModelReply(txt), ModelReply("Hecho."))
    r = run(AgentLoop(default_registry(), chat, ToolContext(ws), tool_mode="text"))
    assert ws.read("t/x.txt") == "contenido" and r.text == "Hecho."
    assert "andromeda:write" in chat.vistos[0][0][0]["content"]


def test_modo_invalido():
    with pytest.raises(ValueError):
        AgentLoop(default_registry(), guion(), ToolContext(None), tool_mode="magia")


# ── modo Plan ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("tool_mode", ["native", "structured", "text"])
def test_plan_expone_solo_lectura_en_los_tres_modos(ws, tool_mode):
    reg = default_registry()
    assert set(reg.names("plan")) == {"read_file", "read_tool_result", "list_dir", "find_files", "search_files", "search_chats"}
    chat = guion(ModelReply("1. Leer\n2. Editar"))
    r = run(AgentLoop(reg, chat, ToolContext(ws), tool_mode=tool_mode, mode="plan"))
    assert r.text.startswith("1. Leer")
    enviado = str(chat.vistos[0])
    assert "write_file" not in enviado and "MODO PLAN" in enviado


def test_plan_rechaza_escritura_aunque_el_modelo_la_pida(ws):
    chat = guion(ModelReply("", [call("write_file", path="x.txt", content="1")]), ModelReply("plan"))
    run(AgentLoop(default_registry(), chat, ToolContext(ws), mode="plan"))
    assert not (ws.root / "x.txt").exists() and "modo Plan" in chat.vistos[1][0][-1]["content"]


def test_plan_aprobado_pasa_a_actuar_con_la_misma_conversacion(ws):
    msgs = [{"role": "user", "content": "ordena mis notas"}]
    chat = guion(ModelReply("1. crear carpeta"), ModelReply("", [call("write_file", path="p.txt", content="x")]), ModelReply("ok"))
    plan = run(AgentLoop(default_registry(), chat, ToolContext(ws), mode="plan"), msgs).text
    msgs2 = approved_plan_messages(msgs, plan + "\n3. (editado por el usuario)")
    assert msgs2[0] == msgs[0] and "aprobó este plan" in msgs2[-1]["content"] and "editado" in msgs2[-1]["content"]
    run(AgentLoop(default_registry(), chat, ToolContext(ws), mode="act"), msgs2)
    assert ws.read("p.txt") == "x"


def test_esquemas_bajo_demanda():
    reg = default_registry()
    assert [s["function"]["name"] for s in reg.schemas("act", {"read_file"})] == ["read_file"]


# ── capacidades ─────────────────────────────────────────────────────────────
def test_capacidades_parse_y_cache():
    caps_mod.clear_cache()
    llamadas = []

    async def fetch(url, name):
        llamadas.append(name)
        return {"capabilities": ["completion", "tools", "thinking"]}
    c1 = asyncio.run(caps_mod.model_capabilities("http://x", "m", fetch))
    c2 = asyncio.run(caps_mod.model_capabilities("http://x", "m", fetch))
    assert c1 == c2 and c1.tools and c1.thinking and not c1.vision and c1.tool_mode == "native" and len(llamadas) == 1
    assert caps_mod.parse_show({"capabilities": ["completion"]}).tool_mode == "structured"
    assert caps_mod.parse_show(None).tool_mode == "structured"


def test_capacidades_si_ollama_falla_va_a_estructurado():
    caps_mod.clear_cache()

    async def fetch(url, name):
        raise OSError("sin conexión")
    assert asyncio.run(caps_mod.model_capabilities("http://y", "m", fetch)).tool_mode == "structured"


# ── API de trabajos ─────────────────────────────────────────────────────────
def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient

    from app import create_app
    return TestClient(create_app())


def _esperar(c, jid, cond, after=0, t=10):
    fin = time.time() + t
    while time.time() < fin:
        r = c.get(f"/api/agent/jobs/{jid}", params={"after": after}).json()
        if cond(r):
            return r
        time.sleep(0.05)
    raise AssertionError(r)


def test_api_trabajo_con_progreso_checkpoint_y_deshacer(tmp_path, monkeypatch):
    import app.routes.agent as ar
    chat = guion(ModelReply("", [call("write_file", path="j.txt", content="job")]), ModelReply("Terminé."))
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: chat)

    async def caps(*a, **k):
        return caps_mod.ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)
    with _client(tmp_path, monkeypatch) as c:
        assert set(c.get("/api/agent/tools", params={"mode": "plan"}).json()["tools"]) >= {"read_file"}
        r = c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": "hola"}], "model": "m"}).json()
        assert "job_id" in r, r
        fin = _esperar(c, r["job_id"], lambda x: x["status"] != "running")
        assert fin["status"] == "done" and fin["result"]["text"] == "Terminé." and r["tool_mode"] == "native"
        assert [e["type"] for e in fin["events"] if e["type"] in ("assistant", "tool", "done")] == ["assistant", "tool", "assistant", "done"]
        parcial = c.get(f"/api/agent/jobs/{r['job_id']}", params={"after": fin["next"] - 1}).json()
        assert [e["type"] for e in parcial["events"]] == ["done"]
        assert (tmp_path / "ws" / "j.txt").read_text() == "job"
        assert c.post(f"/api/files/checkpoints/{r['checkpoint']}/restore", json={}).status_code == 200
        assert not (tmp_path / "ws" / "j.txt").exists()
        assert c.get("/api/agent/jobs/nope").status_code == 404
        assert c.post("/api/agent/jobs", json={"messages": [], "model": "m"}).status_code == 400


def test_api_cancelar_trabajo(tmp_path, monkeypatch):
    import app.routes.agent as ar

    async def lento(messages, opts):
        await asyncio.sleep(0.3)
        return ModelReply("", [call("list_dir")])
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: lento)

    async def caps(*a, **k):
        return caps_mod.ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)
    with _client(tmp_path, monkeypatch) as c:
        jid = c.post("/api/agent/jobs", json={"messages": [{"role": "user", "content": "x"}], "model": "m",
                                              "max_rounds": 50}).json()["job_id"]
        assert c.post(f"/api/agent/jobs/{jid}/cancel").json()["cancelled"] is True
        fin = _esperar(c, jid, lambda x: x["status"] != "running")
        assert fin["status"] == "cancelled"
        assert c.post(f"/api/agent/jobs/{jid}/cancel").json()["cancelled"] is False
