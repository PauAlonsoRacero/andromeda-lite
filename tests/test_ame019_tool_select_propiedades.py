"""AME-019 — clasificación por propiedades, K respetado con URL y always_load."""
from types import SimpleNamespace

from app.mcp import tool_select as ts


def T(name, desc="", props=None, ann=None, sid="srv"):
    return SimpleNamespace(name=name, description=desc, input_schema={"type": "object", "properties": {p: {"type": "string"} for p in (props or [])}},
                           annotations=ann or {}, server_id=sid)


def test_escritura_por_propiedades_no_solo_por_nombre():
    cfg = ts.load_routing()
    assert ts.writes_files(T("save_note", props=["path", "content"]), cfg)           # nombre fuera de la lista
    assert ts.writes_files(T("sync", props=["path"]), cfg)                          # desconocida con ruta ⇒ posible escritura
    assert ts.writes_files(T("hacer", ann={"destructiveHint": True}, props=["path"]), cfg)
    assert ts.writes_files(T("cosa", ann={"readOnlyHint": False}, props=["folder"]), cfg)
    assert not ts.writes_files(T("read_file", props=["path"]), cfg)
    assert not ts.writes_files(T("cosa", ann={"readOnlyHint": True}, props=["path"]), cfg)
    assert not ts.writes_files(T("send_email", props=["to", "subject"]), cfg)        # otros efectos: permisos de ejecución
    assert not ts.writes_files(T("get_time"), cfg)


def test_select_no_ofrece_escritura_renombrada():
    tools = [T("save_note", "guarda una nota de archivo", ["path", "content"]), T("list_notes", "lista notas de archivo", ["path"])]
    names = [t.name for t in ts.select(tools, "lista las notas de archivo")]
    assert "save_note" not in names and "list_notes" in names


def test_url_y_always_load_no_superan_k_ni_reintroducen_bloqueadas(monkeypatch):
    cfg = dict(ts.load_routing())
    cfg["always_load"] = ["get_time", "save_note", "fetch_page", "get_a", "get_b"]
    tools = [T("fetch_page", "fetch a web page url", ["url"]), T("fetch_other", "fetch other url", ["url"]),
             T("get_time", "hora actual"), T("get_a", "a"), T("get_b", "b"), T("save_note", "guarda", ["path", "content"]),
             T("read_docs", "leer docs https url", ["q"])]
    for k in (1, 2, 3):
        out = ts.select(tools, "lee https://x.test/y docs", k=k, cfg=cfg)
        names = [t.name for t in out]
        assert len(names) <= k, (k, names)
        assert "save_note" not in names
    # sin URL: la web no se reintroduce por always_load
    names = [t.name for t in ts.select(tools, "dame la hora", k=3, cfg=cfg)]
    assert "fetch_page" not in names and len(names) <= 3
