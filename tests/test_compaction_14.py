"""1.4 §6 — datos exactos sin modelo en el resumen, resumen visible/editable/deshacible y freno anti-bucle."""
import asyncio

from app.agent.loop import MAX_COMPACTIONS, AgentLoop, ModelReply
from app.agent.tools import ToolContext, default_registry
from app.context import compact as C
from app.context.facts import FACTS_HEADER, extract_facts, render_facts
from app.context.meter import ContextMeter
from app.core.workspace import Workspace


def run(c):
    return asyncio.run(c)


def _call(name, **args):
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}


def _res(name, text):
    return {"role": "tool", "tool_name": name, "content": text}


HIST = [
    {"role": "user", "content": "arregla el login"},
    _call("read_file", path="auth.py"), _res("read_file", "x"),
    _call("edit_file", path="auth.py", find="a", replace="b"), _res("edit_file", "ok"),
    _call("run_command", command="pytest   -q  tests/"), _res("run_command", "1 failed"),
    _call("write_file", path="nuevo.py", content="x"), _res("write_file", "Error: ruta fuera del proyecto"),
    _call("read_file", path="auth.py"), _res("read_file", "y"),
]


def test_extrae_archivos_comandos_y_errores_literalmente():
    f = extract_facts(HIST)
    assert f["written"] == ["auth.py", "nuevo.py"]
    assert f["read"] == []                                      # auth.py ya figura como modificado
    assert f["commands"] == ["pytest -q tests/"]                # espacios normalizados
    assert f["errors"] == ["write_file → Error: ruta fuera del proyecto"]
    txt = render_facts(f)
    assert txt.startswith(FACTS_HEADER) and "`pytest -q tests/`" in txt and "Archivos modificados: auth.py, nuevo.py" in txt


def test_sin_herramientas_no_hay_datos_ni_ruido():
    f = extract_facts([{"role": "user", "content": "hola"}, {"role": "assistant", "content": "hola"}])
    assert render_facts(f) == ""


def test_limites_y_deduplicado():
    ms = []
    for i in range(30):
        ms += [_call("read_file", path=f"f{i}.py"), _res("read_file", "x")]
    ms += [_call("read_file", path="f29.py"), _res("read_file", "x")]
    f = extract_facts(ms)
    assert len(f["read"]) == 12 and f["read"][-1] == "f29.py" and len(set(f["read"])) == 12


def test_el_bloque_de_resumen_lleva_los_datos_exactos_aunque_el_modelo_no_los_mencione():
    cuerpo = HIST + [{"role": "assistant", "content": "listo"}] * 10 + [{"role": "user", "content": "gracias"}]

    async def summ(prev, new):
        return "charla sobre un login"

    out, info = run(C.compact_messages(cuerpo, store=None, conv="c", keep_recent=3, summarizer=summ))
    bloque = next(m for m in out if C.SUMMARY_MARK in str(m["content"]))["content"]
    assert info["compacted"] and info["facts"]
    assert "charla sobre un login" in bloque and "auth.py" in bloque and "pytest -q tests/" in bloque


def test_editar_y_deshacer_el_resumen(tmp_path):
    st = C.SummaryStore(tmp_path / "s.db")
    assert st.edit("c", "x") is False
    st.put("c", 5, "cadena", "viejo")
    assert st.edit("c", "nuevo texto") is True
    assert st.get("c") == (5, "cadena", "nuevo texto")          # conserva lo que cubre
    st.delete("c")
    assert st.get("c") is None


def test_api_del_resumen(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    from app.routes import agent as ra
    ra._SUMMARIES = None
    with _client(tmp_path, monkeypatch) as c:
        assert c.get("/api/agent/summary/c1").json() == {"exists": False, "summary": "", "covered": 0}
        assert c.put("/api/agent/summary/c1", json={"summary": "x"}).status_code == 404
        ra._summary_store().put("c1", 7, "h", "original")
        assert c.get("/api/agent/summary/c1").json() == {"exists": True, "covered": 7, "summary": "original"}
        assert c.put("/api/agent/summary/c1", json={"summary": "  "}).status_code == 400
        assert c.put("/api/agent/summary/c1", json={"summary": "x" * 4001}).status_code == 413
        assert c.put("/api/agent/summary/c1", json={"summary": "editado"}).status_code == 200
        assert c.get("/api/agent/summary/c1").json()["summary"] == "editado"
        assert c.delete("/api/agent/summary/c1").status_code == 200
        assert c.get("/api/agent/summary/c1").json()["exists"] is False
    ra._SUMMARIES = None


def test_freno_anti_bucle_tras_varias_compactaciones(tmp_path):
    """Si tras resumir vuelve a no caber, se deja de resumir y se avisa una sola vez."""
    (tmp_path / "a.txt").write_text("\n".join("dato " * 10 for _ in range(60)))
    ws = Workspace(root=tmp_path)
    n = {"i": 0}

    async def chat(messages, opts):
        n["i"] += 1
        if n["i"] <= 14:
            return ModelReply("x" * 3000, [{"name": "read_file", "arguments": {"path": "a.txt", "offset": n["i"]}}])
        return ModelReply("fin")

    async def fake_compact(messages, **kw):               # «compacta» pero no consigue reducir nada: el caso del bucle
        return messages, {"compacted": True, "summarized": 1}

    import app.context.compact as cc
    orig = cc.compact_messages
    cc.compact_messages = fake_compact
    try:
        loop = AgentLoop(default_registry(), chat, ToolContext(ws), num_ctx=1024, meter=ContextMeter(tmp_path / "m.db"), model="m", max_rounds=20)
        res = run(loop.run([{"role": "user", "content": "lee a.txt " * 40}] + [{"role": "assistant", "content": "y" * 400}] * 10))
    finally:
        cc.compact_messages = orig
    ev = [e["type"] for e in res.events]
    assert ev.count("compacted") == MAX_COMPACTIONS and ev.count("compaction_limit") == 1
