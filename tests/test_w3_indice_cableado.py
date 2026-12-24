"""W3 (8-dic): cableado del índice de código (IX-01…IX-04) y contexto anidado (CC2-09/10). Sin red ni modelo."""
from types import SimpleNamespace

import pytest

from app.agent import code_tools as ct
from app.agent import nested_instructions as ni
from app.agent.loop import AgentLoop
from app.agent.tools import ToolContext, ToolRegistry
from app.code import index_store as ix
from app.core.workspace import Workspace

PY = "def principal():\n    return 1\n"
JS_DEF = "export default { maxContentLength: -1, timeout: 0 };\n"
JS_FN = "export function hasMaxContentLength(x) {\n  return x > 0;\n}\n"


@pytest.fixture(autouse=True)
def _limpio(monkeypatch):
    ct._IDX.clear()
    monkeypatch.delenv(ix.ENV_FLAG, raising=False)
    yield
    for idx, _t in ct._IDX.values():
        idx.close()
    ct._IDX.clear()


def _ctx(tmp_path, files):
    root = tmp_path / "p"
    for rel, txt in files.items():
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(txt)
    return root, ToolContext(workspace=Workspace(root), extra={"code_index_db": str(tmp_path / "t.db")})


# ── 1) hook de edición ──────────────────────────────────────────────────────────────────────────
def test_hook_edicion_actualiza_el_indice_solo_con_flag(tmp_path, monkeypatch):
    root, ctx = _ctx(tmp_path, {"a.py": PY})
    monkeypatch.setenv(ix.ENV_FLAG, "1")
    idx = ct._code_index(ctx)                                   # construye y abre el índice de esta raíz
    assert not idx.find_symbols("nueva_fn")
    (root / "a.py").write_text(PY + "\ndef nueva_fn():\n    return 2\n")
    r = ct.index_touch(root, ["a.py"])
    assert r and r["changed"] == 1
    assert idx.find_symbols("nueva_fn")                         # visible sin esperar al refresco de 2 s
    (root / "b.py").write_text("def otra():\n    pass\n")
    ct.index_touch(root, [str(root / "b.py"), "../fuera.py", "/etc/passwd"])     # absoluta dentro vale; fuera del workspace se ignora
    assert idx.find_symbols("otra")
    (root / "c.py").write_text("def apagada():\n    pass\n")
    monkeypatch.delenv(ix.ENV_FLAG)
    assert ct.index_touch(root, ["c.py"]) is None and not idx.find_symbols("apagada")


def test_hook_no_construye_indice_ni_lanza(tmp_path, monkeypatch):
    root, _ctx_ = _ctx(tmp_path, {"a.py": PY})
    monkeypatch.setenv(ix.ENV_FLAG, "1")
    assert ct.index_touch(root, ["a.py"]) is None               # sin índice abierto: no hay barrido completo por editar
    assert ct.index_touch("/no/existe", ["x.py"]) is None


def test_loop_llama_al_hook_en_ediciones(tmp_path, monkeypatch):
    root, ctx = _ctx(tmp_path, {"a.py": PY})
    monkeypatch.setenv(ix.ENV_FLAG, "1")
    idx = ct._code_index(ctx)
    (root / "a.py").write_text(PY + "\ndef desde_loop():\n    pass\n")
    AgentLoop._index_touch(SimpleNamespace(ctx=ctx), {"path": "a.py"})
    assert idx.find_symbols("desde_loop")
    AgentLoop._index_touch(SimpleNamespace(ctx=None), {"path": "a.py"})       # nunca propaga
    AgentLoop._index_touch(SimpleNamespace(ctx=ctx), "no es dict")


# ── 2) escalado estructural → texto (caso X08) ──────────────────────────────────────────────────
def test_escalado_a_texto_cuando_ningun_simbolo_es_el_nombre(tmp_path, monkeypatch):
    _root, ctx = _ctx(tmp_path, {"defaults.js": JS_DEF, "adapters.js": JS_FN})
    monkeypatch.setenv(ix.ENV_FLAG, "1")
    reg = ToolRegistry()
    ct.register_code_tools(reg)
    out = reg.get("buscar_simbolo").handler(ctx, {"name": "maxContentLength"})
    assert "hasMaxContentLength" in out and "[escalado a texto]" in out and "defaults.js:1" in out
    exacto = reg.get("buscar_simbolo").handler(ctx, {"name": "hasMaxContentLength"})
    assert "escalado" not in exacto                                          # nombre exacto: no se escala
    vacio = reg.get("referencias").handler(ctx, {"name": "maxContentLength"})
    assert "defaults.js:1" in vacio and "[escalado a texto]" in vacio
    sin = reg.get("llamadores").handler(ctx, {"name": "noExisteEnNingunSitio"})
    assert "tampoco aparece" in sin


def test_grep_word_palabra_completa_y_exclusiones(tmp_path):
    root, _ = _ctx(tmp_path, {"a.js": "const x = maxContentLengthX; // maxContentLength\n", "node_modules/m.js": "maxContentLength\n"})
    i = ix.CodeIndex(root, tmp_path / "g.db")
    i.update()
    h = i.grep_word("maxContentLength")
    assert [(x["path"], x["line"]) for x in h] == [("a.js", 1)]              # no casa maxContentLengthX ni node_modules
    i.close()


# ── 3) CC2-09: lista de exclusión ───────────────────────────────────────────────────────────────
def test_lista_exclusion_andromeda_ignore_y_reinclusion(tmp_path):
    root, _ = _ctx(tmp_path, {"src/a.py": PY, "gen/g.py": PY, "vendor/v.py": PY, "otro/o.py": PY, "pb/gen.py": PY})
    (root / ".andromedaignore").write_text("gen/\n!vendor/\n")
    (root / ".andromeda").mkdir()
    (root / ".andromeda" / "ignore").write_text("otro/\n")
    i = ix.CodeIndex(root, tmp_path / "i.db")
    i.update()
    ficheros = {r["path"] for r in i.db.execute("SELECT path FROM files")}
    assert "src/a.py" in ficheros and "pb/gen.py" in ficheros
    assert "gen/g.py" not in ficheros and "otro/o.py" not in ficheros
    assert "vendor/v.py" in ficheros                                         # `!vendor/` reincluye una exclusión por defecto
    (root / "gen" / "g.py").write_text(PY + "\ndef nuevo():\n    pass\n")
    i.update(["gen/g.py"])
    assert not i.find_symbols("nuevo")                                       # por evento también se respeta
    i.close()


def test_sin_lista_el_comportamiento_no_cambia(tmp_path):
    root, _ = _ctx(tmp_path, {"src/a.py": PY, "vendor/v.py": PY, "node_modules/n.py": PY})
    i = ix.CodeIndex(root, tmp_path / "i.db")
    i.update()
    assert {r["path"] for r in i.db.execute("SELECT path FROM files")} == {"src/a.py"}
    i.close()


# ── 4) CC2-10: instrucciones anidadas ───────────────────────────────────────────────────────────
def _arbol(tmp_path):
    root = tmp_path / "w"
    (root / "svc" / "api").mkdir(parents=True)
    (root / "libs").mkdir()
    (root / "ANDROMEDA.md").write_text("raiz")
    (root / "svc" / "AGENTS.md").write_text("svc: usa pytest")
    (root / "svc" / "api" / "ANDROMEDA.md").write_text("verify: make x\napi: no cambies rutas")
    (root / "svc" / "api" / "AGENTS.md").write_text("ignorado: manda ANDROMEDA.md")
    (root / "svc" / "api" / "h.py").write_text("x=1")
    (root / "libs" / "CLAUDE.md").write_text("claude libs")
    return root


def test_anidadas_de_fuera_a_dentro_una_sola_vez_y_sin_verify(tmp_path):
    root = _arbol(tmp_path)
    seen: set = set()
    r = ni.load_for(root, ["svc/api/h.py"], seen, trusted=True)
    assert [x[0] for x in r] == ["svc/AGENTS.md", "svc/api/ANDROMEDA.md"]
    assert "verify" not in r[1][1] and "api: no cambies" in r[1][1] and "ignorado" not in r[1][1]
    assert ni.load_for(root, ["svc/api/h.py", "svc/otro.py"], seen, trusted=True) == []      # ya cargadas
    assert ni.load_for(root, ["libs/x.py"], set(), trusted=True) == []                         # CLAUDE.md solo si se activa
    assert [x[0] for x in ni.load_for(root, ["libs/x.py"], set(), trusted=True, use_claude_files=True)] == ["libs/CLAUDE.md"]
    assert ni.load_for(root, ["raiz.py", "../fuera/x.py", "/etc/passwd"], set(), trusted=True) == []      # la raíz no se repite; fuera no entra


def test_anidadas_respetan_confianza_modo_seguro_y_limites(tmp_path, monkeypatch):
    root = _arbol(tmp_path)
    assert ni.load_for(root, ["svc/api/h.py"], set(), trusted=False) == []
    monkeypatch.setenv("ANDROMEDA_SAFE_MODE", "safe")
    from app.core import safe_mode
    if safe_mode.blocks("instructions"):
        assert ni.load_for(root, ["svc/api/h.py"], set(), trusted=True) == []
    monkeypatch.delenv("ANDROMEDA_SAFE_MODE")
    (root / "svc" / "AGENTS.md").write_text("\n".join(f"linea {i} " + "x" * 60 for i in range(200)))
    r = ni.load_for(root, ["svc/api/h.py"], set(), trusted=True)
    assert all(len(t) <= ni.MAX_CHARS_EACH + 600 for _p, t in r)              # fit_text puede añadir la reserva de críticas
    assert sum(len(t) for _p, t in r) <= ni.MAX_TOTAL + 600


def test_loop_inyecta_anidadas_una_vez_y_no_hace_nada_sin_archivos(tmp_path):
    root = _arbol(tmp_path)
    emitidos = []
    yo = SimpleNamespace(instructions=SimpleNamespace(trusted=True), ctx=SimpleNamespace(workspace=SimpleNamespace(root=root)),
                         _emit=lambda **kw: emitidos.append(kw))
    yo.__dict__.setdefault("x", 1)
    msgs: list = []
    llamada = [{"name": "read_file", "arguments": {"path": "svc/api/h.py"}}]
    AgentLoop._inject_nested_instructions(yo, msgs, llamada)
    assert len(msgs) == 2 and "svc/api/ANDROMEDA.md" in msgs[1]["content"] and emitidos[0]["type"] == "rule"
    AgentLoop._inject_nested_instructions(yo, msgs, llamada)
    assert len(msgs) == 2                                                      # no se repite
    vacio = []
    AgentLoop._inject_nested_instructions(yo, vacio, [{"name": "read_file", "arguments": {"path": "libs/x.py"}}, {"name": "x", "arguments": "no-dict"}])
    assert vacio == []                                                         # sin ANDROMEDA.md/AGENTS.md: nada cambia
    sin_conf = SimpleNamespace(instructions=SimpleNamespace(trusted=False), ctx=yo.ctx, _emit=yo._emit)
    AgentLoop._inject_nested_instructions(sin_conf, vacio, llamada)
    AgentLoop._inject_nested_instructions(SimpleNamespace(instructions=None, ctx=yo.ctx, _emit=yo._emit), vacio, llamada)
    assert vacio == []


# ── 5) HTTP y registro ─────────────────────────────────────────────────────────────────────────
@pytest.fixture
def cliente(monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    from app.core import projects
    root = projects.project_root("w3-idx-test", create=True)
    (root / "a.py").write_text("import os\n\n\ndef principal():\n    return helper()\n\n\ndef helper():\n    return os.sep\n")
    (root / "b.py").write_text("from a import helper\n\n\ndef otra():\n    return helper()\n")
    yield TestClient(create_app())
    import shutil
    shutil.rmtree(root.parent, ignore_errors=True)


def test_http_apagado_por_defecto(cliente):
    for m, u in (("get", "status"), ("post", "update"), ("get", "symbol"), ("get", "map"), ("get", "doctor"), ("post", "reset")):
        r = getattr(cliente, m)(f"/api/code-index/{u}", params={"project": "w3-idx-test"})
        assert r.status_code == 200 and r.json()["enabled"] is False, u


def test_http_rutas_con_flag(cliente, monkeypatch):
    monkeypatch.setenv(ix.ENV_FLAG, "1")
    p = {"project": "w3-idx-test"}
    r = cliente.post("/api/code-index/update", params=p).json()
    assert r["enabled"] and r["added"] == 2
    st = cliente.get("/api/code-index/status", params=p).json()
    assert st["enabled"] and st["files"] == 2 and st["symbols"] >= 3
    s = cliente.get("/api/code-index/symbol", params={**p, "name": "helper"}).json()
    assert s["results"][0]["path"] == "a.py" and s["results"][0]["exact"]
    m = cliente.get("/api/code-index/map", params={**p, "q": "helper", "budget": 256}).json()
    assert m["enabled"] and "a.py" in str(m)
    d = cliente.get("/api/code-index/doctor", params=p).json()
    assert d["enabled"] and isinstance(d["checks"], list)
    from app.core import projects
    (projects.project_root("w3-idx-test") / "c.py").write_text("def nuevo():\n    pass\n")
    u = cliente.post("/api/code-index/update", params=p, json={"paths": ["c.py"]}).json()
    assert u["added"] == 1 and u["unchanged"] == 0
    assert cliente.post("/api/code-index/reset", params=p).json()["reset"] is True
    assert cliente.get("/api/code-index/status", params=p).json()["files"] == 0
    assert cliente.get("/api/code-index/status", params={"project": "../x"}).status_code == 400


def test_registro_de_las_4_herramientas_segun_flag(monkeypatch):
    nombres = ("buscar_simbolo", "referencias", "llamadores", "esquema_archivo")
    reg = ToolRegistry()
    ct.register_code_tools(reg)
    assert all(reg.get(n) is None for n in nombres)
    monkeypatch.setenv(ix.ENV_FLAG, "1")
    reg = ToolRegistry()
    ct.register_code_tools(reg)
    assert all(reg.get(n) is not None and reg.get(n).read_only for n in nombres)
