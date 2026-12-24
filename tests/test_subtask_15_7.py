"""15.7 — subtarea de solo lectura con el mismo modelo: apagada por defecto, secuencial, profundidad 1, sin escritura ni web, resultado = DATOS."""
import asyncio

from app.agent.loop import AgentLoop, ModelReply
from app.agent.tools import ToolContext, default_registry
from app.core.workspace import Workspace


def run(c):
    return asyncio.run(c)


def call(name, **a):
    return ModelReply("", [{"name": name, "arguments": a}])


def _loop(tmp_path, chat):
    (tmp_path / "auth.py").write_text("def login():\n    return True\n")
    return AgentLoop(default_registry(), chat, ToolContext(Workspace(root=tmp_path, versions=False)), tool_mode="native")


def test_apagada_por_defecto_no_hay_herramienta(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_SUBTASK", raising=False)
    assert default_registry().get("explore") is None


def test_encendida_se_anuncia_como_solo_lectura(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SUBTASK", "1")
    t = default_registry().get("explore")
    assert t is not None and t.read_only and t.category == "subtask"


def test_la_subtarea_explora_y_devuelve_resumen_como_datos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SUBTASK", "1")
    vistos = []

    async def chat(msgs, opts):
        es_sub = any("Eres una subtarea" in str(m.get("content")) for m in msgs)
        vistos.append((es_sub, [t["function"]["name"] for t in opts.get("tools", [])]))
        if es_sub:
            if not any(m.get("role") == "tool" for m in msgs):
                return call("read_file", path="auth.py")
            return ModelReply("El login está en auth.py (def login).", [])
        if not any(m.get("role") == "tool" for m in msgs):
            return call("explore", question="¿dónde está el login?")
        return ModelReply("Hecho: el login está en auth.py.", [])
    lp = _loop(tmp_path, chat)
    r = run(lp.run([{"role": "system", "content": "S"}, {"role": "user", "content": "busca el login"}]))
    assert "auth.py" in r.text
    tool_ev = [e for e in lp.events if e["type"] == "tool" and e["name"] == "explore"][0]
    assert tool_ev["ok"] and "DATOS" in tool_ev["result"]
    sub_tools = [names for es, names in vistos if es][0]
    assert "read_file" in sub_tools
    assert not {"write_file", "edit_file", "delete", "move", "copy", "fetch_url", "explore", "update_plan", "run_command"} & set(sub_tools)


def test_una_subtarea_no_lanza_otra(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SUBTASK", "1")
    lp = _loop(tmp_path, None)
    lp._is_sub = True
    assert "no puede lanzar otra" in run(lp._subtask({"question": "x"}))


def test_pregunta_vacia_y_fallo_no_tumban(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SUBTASK", "1")

    async def chat(msgs, opts):
        raise RuntimeError("boom")
    lp = _loop(tmp_path, chat)
    assert "indica la pregunta" in run(lp._subtask({"question": " "}))
    out = run(lp._subtask({"question": "algo"}))
    assert "DATOS" in out


def test_dos_explore_en_la_misma_ronda_no_corren_a_la_vez(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SUBTASK", "1")
    activo = {"n": 0, "max": 0}

    async def chat(msgs, opts):
        if any("Eres una subtarea" in str(m.get("content")) for m in msgs):
            activo["n"] += 1; activo["max"] = max(activo["max"], activo["n"])
            await asyncio.sleep(0.05)
            activo["n"] -= 1
            return ModelReply("ok", [])
        if not any(m.get("role") == "tool" for m in msgs):
            return ModelReply("", [{"name": "explore", "arguments": {"question": "a"}}, {"name": "explore", "arguments": {"question": "b"}}])
        return ModelReply("fin", [])
    lp = _loop(tmp_path, chat)
    run(lp.run([{"role": "user", "content": "x"}]))
    assert activo["max"] == 1
