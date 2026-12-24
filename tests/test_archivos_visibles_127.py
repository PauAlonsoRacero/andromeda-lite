"""ARCHIVOS (23-dic): lo que crea el agente se ve y se abre en el chat, en Andromeda Code y en el hilo donde se hizo.

Pau: «cuando crea archivos simplemente te dice que lo ha creado pero no tienes forma de verlo en el chat ni en el hilo». Causas: en Code
la tarjeta se quitaba y la ruta se buscaba en la carpeta de trabajo (404 u otro archivo con el mismo nombre)."""
from types import SimpleNamespace

import pytest

from app.agent import capabilities as caps_mod
from app.agent.loop import ModelReply
from app.agent.task_intent import Intent, file_created
from app.core.workspace import Workspace
from app.execution.tools import ToolContext, ToolRegistry, default_registry
from tests.test_code_threads_15dic import _esperar, cli  # noqa: F401 — misma app real con una carpeta de Code registrada


def _ctx(tmp_path, **extra):
    return ToolContext(workspace=Workspace(root=tmp_path), extra=dict(extra))


def _run(reg: ToolRegistry, ctx, name, **args):
    return reg.get(name).handler(ctx, args)


# ── lo que anota cada herramienta ─────────────────────────────────────────────

def test_escribir_copiar_mover_y_editar_dejan_constancia(tmp_path):
    ctx, reg = _ctx(tmp_path), default_registry()
    _run(reg, ctx, "write_file", path="a.html", content="<p>hola</p>")
    _run(reg, ctx, "copy", src="a.html", dst="b.html")
    _run(reg, ctx, "move", src="b.html", dst="c.html")
    _run(reg, ctx, "edit_file", path="a.html", find="hola", replace="adiós")
    _run(reg, ctx, "write_file", path="x.py", content="a = 1\n")
    _run(reg, ctx, "edit_file", path="x.py", find="1", replace="2")          # código editado: ya sale en Revisión, no es una entrega
    o = [(x["path"], x.get("op", "created")) for x in ctx.extra["outputs"]]
    assert o == [("a.html", "created"), ("b.html", "created"), ("c.html", "created"), ("a.html", "edited"), ("x.py", "created")]
    assert all(x["size"] > 0 for x in ctx.extra["outputs"])


def test_presentacion_deja_constancia(tmp_path):
    pytest.importorskip("pptx")
    from app.agent.presentations import register_presentation_tools
    ctx, reg = _ctx(tmp_path), ToolRegistry()
    register_presentation_tools(reg)
    _run(reg, ctx, "create_presentation", path="charla.pptx", content="# Charla\nSub\n\n## Uno\n- a")
    assert [(x["path"], x["format"]) for x in ctx.extra["outputs"]] == [("charla.pptx", "pptx")]


def test_archivos_hechos_por_un_comando(tmp_path):
    from app.execution.commands import _note_command_files
    antes = {"viejo.csv": (1, 1), "igual.md": (1, 1)}
    nuevos = {"viejo.csv": (2, 5), "igual.md": (1, 1), "informe.docx": (2, 9), ".cache.html": (2, 9), "node.lock": (2, 2),
              "build/index.html": (2, 2), "vacio.md": (2, 0)}
    ctx = _ctx(tmp_path)
    _note_command_files(ctx, antes, nuevos)
    assert {(x["path"], x.get("op", "created")) for x in ctx.extra["outputs"]} == {("viejo.csv", "edited"), ("informe.docx", "created")}
    ctx = _ctx(tmp_path)
    _note_command_files(ctx, {}, {f"f{i}.html": (1, 1) for i in range(200)})
    assert len(ctx.extra["outputs"]) <= 12


def test_artefacto_creado_deja_constancia(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    from app.artifacts.tools import register_artifact_tools
    ctx, reg = _ctx(tmp_path / "w"), ToolRegistry()
    register_artifact_tools(reg)
    _run(reg, ctx, "artifact_create", type="docs", title="Informe anual", markdown="# Informe\n\ntexto")
    (o,) = ctx.extra["outputs"]
    assert o["artifact"] and o["title"] == "Informe anual" and o["format"] == "docs" and not o.get("path")


def test_una_edicion_no_cuenta_como_archivo_creado():
    pide = Intent(kind="create_file")
    assert not file_created([{"type": "output_created", "path": "a.html", "op": "edited"}], pide)
    assert file_created([{"type": "output_created", "path": "a.html"}], pide)


def test_resumen_de_archivos_de_un_turno():
    from app.execution.tools import collect_files
    ev = [{"type": "output_created", "path": "a.html", "size": 1, "folder": "f"},
          {"type": "output_created", "path": "a.html", "size": 9, "folder": "f", "op": "edited"},
          {"type": "output_created", "path": "b.md", "size": 2, "folder": "f"},
          {"type": "tool", "name": "move", "ok": True, "args": {"src": "b.md", "dst": "c.md"}},
          {"type": "output_created", "path": "d/e.md", "size": 2, "folder": "f"},
          {"type": "tool", "name": "delete", "ok": True, "args": {"path": "d"}},
          {"type": "output_created", "artifact": "x1", "title": "T", "format": "docs"}, {"type": "text"}]
    r = collect_files(ev)
    assert r == [{"path": "a.html", "size": 9, "folder": "f"}, {"artifact": "x1", "title": "T", "format": "docs"}]


# ── rutas: la carpeta correcta ────────────────────────────────────────────────

@pytest.fixture
def carpeta(cli, tmp_path, monkeypatch):  # noqa: F811
    c, h, fid, proy = cli
    ws = tmp_path / "trabajo"
    ws.mkdir(exist_ok=True)
    monkeypatch.setattr("app.routes.files.get_workspace_root", lambda: ws)
    (ws / "index.html").write_text("OTRO", encoding="utf-8")
    (proy / "web").mkdir()
    (proy / "index.html").write_text("<h1>BUENO</h1>", encoding="utf-8")
    (proy / "web" / "estilo.css").write_text("h1{color:red}", encoding="utf-8")
    (proy / ".env").write_text("CLAVE=1", encoding="utf-8")
    return c, h, fid, proy


def test_se_sirve_el_archivo_de_la_carpeta_de_code(carpeta):
    c, h, fid, _ = carpeta
    r = c.get("/api/files/raw", params={"path": "index.html", "folder": fid}, headers=h)
    assert r.status_code == 200 and "BUENO" in r.text and "sandbox" in r.headers["content-security-policy"]
    assert c.get("/api/files/raw", params={"path": "index.html"}, headers=h).text == "OTRO"
    v = c.get(f"/api/code/folders/{fid}/fs/view/index.html", headers=h)
    assert v.status_code == 200 and "BUENO" in v.text and "sandbox" in v.headers["content-security-policy"]
    assert v.headers["x-frame-options"] == "SAMEORIGIN"
    assert c.get(f"/api/code/folders/{fid}/fs/view/web/estilo.css", headers=h).text.startswith("h1{")


def test_la_pagina_se_ve_con_su_css_sus_imagenes_y_sus_scripts(carpeta):
    """El iframe aislado no puede pedir nada al servidor: sin esto la página salía sin estilos."""
    c, h, fid, proy = carpeta
    (proy / "web" / "l.svg").write_text("<svg/>", encoding="utf-8")
    (proy / "web" / "a.js").write_text("var a = '</script>'", encoding="utf-8")
    (proy / "web" / "estilo.css").write_text("h1{background:url(l.svg)}", encoding="utf-8")
    (proy / "web" / "p.html").write_text('<link rel="stylesheet" href="estilo.css"><link rel=stylesheet href="../.env"><link rel=stylesheet href="https://x.y/z.css">'
                                          '<img src="l.svg"><img src="../../fuera.png"><script src="a.js" defer></script><body><h1>ñ</h1></body>', encoding="utf-8")
    u = f"/api/code/folders/{fid}/fs/view/web/p.html"
    r = c.get(u, headers=h).text
    assert '<style>h1{background:url("data:image/svg+xml;base64,' in r and '<img src="data:image/svg+xml;base64,' in r and "ñ" in r
    assert 'src="a.js"' in r and "CLAVE" not in r and "https://x.y/z.css" in r and '"../../fuera.png"' in r
    s = c.get(u, params={"scripts": 1}, headers=h)
    assert "var a = '<\\/script>'</script></body>" in s.text and "connect-src 'none'" in s.headers["content-security-policy"]


def test_ni_sensibles_ni_fuera_ni_otra_carpeta(carpeta):
    c, h, fid, _ = carpeta
    for url in ("/api/files/raw", "/api/files/preview"):
        assert c.get(url, params={"path": ".env", "folder": fid}, headers=h).status_code == 403
        assert c.get(url, params={"path": "../../x.html", "folder": fid}, headers=h).status_code == 400
        assert c.get(url, params={"path": "index.html", "folder": "no-existe"}, headers=h).status_code == 404      # nunca cae a otra carpeta
    assert c.get(f"/api/code/folders/{fid}/fs/view/.env", headers=h).status_code == 403
    assert c.get(f"/api/code/folders/{fid}/fs/view/nada.html", headers=h).status_code == 404


def test_descargar_desde_la_carpeta_de_code(carpeta, tmp_path, monkeypatch):
    c, h, fid, _ = carpeta
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path / "casa")
    (tmp_path / "casa" / "Downloads").mkdir(parents=True, exist_ok=True)
    r = c.post("/api/files/export", headers=h, json={"path": "index.html", "folder": fid})
    assert r.status_code == 200, r.text
    assert "BUENO" in (tmp_path / "casa" / "Downloads" / r.json()["name"]).read_text(encoding="utf-8")
    assert c.post("/api/files/export", headers=h, json={"path": ".env", "folder": fid}).status_code == 403


def test_la_portada_de_un_documento_se_puede_incrustar(carpeta):
    docx = pytest.importorskip("docx")
    c, h, fid, proy = carpeta
    d = docx.Document()
    d.add_paragraph("Hola informe")
    d.save(proy / "i.docx")
    r = c.get("/api/files/preview", params={"path": "i.docx", "folder": fid}, headers=h)
    assert r.status_code == 200 and "Hola informe" in r.text
    assert "frame-ancestors 'self'" in r.headers["content-security-policy"] and r.headers["x-frame-options"] == "SAMEORIGIN"


# ── turno real ────────────────────────────────────────────────────────────────

def _guiones(monkeypatch, *pasos):
    import app.routes.agent as ar
    it = iter(pasos)

    async def chat(messages, opts):
        p = next(it)
        if isinstance(p, Exception):
            raise p
        return p
    monkeypatch.setattr(ar, "make_chat", lambda *a, **k: chat)

    async def caps(*a, **k):
        return caps_mod.ModelCaps(tools=True)
    monkeypatch.setattr(ar, "model_capabilities", caps)


ESCRIBE = ModelReply("", [{"name": "write_file", "arguments": {"path": "informe.html", "content": "<h1>Informe</h1>"}}])


def _hilo(c, h, fid):
    r = c.post("/api/code/threads", headers=h, json={"folder_id": fid, "task": "Crea informe.html", "model": "m",
                                                      "opts": {"permission_mode": "accept_edits"}})
    assert r.status_code == 200, r.text
    return r.json()["thread"]["id"]


def test_el_hilo_guarda_los_archivos_del_turno(cli, monkeypatch):  # noqa: F811
    c, h, fid, proy = cli
    _guiones(monkeypatch, ESCRIBE, ModelReply("Listo, he creado informe.html."), ModelReply("Listo, he creado informe.html."))
    tid = _hilo(c, h, fid)
    fin = _esperar(c, h, tid, lambda x: x["thread"]["state"] in ("review_ready", "failed"))
    m = fin["messages"][-1]
    assert (proy / "informe.html").is_file() and m["author"] == "agent"
    (f,) = m["data"]["files"]
    assert f["path"] == "informe.html" and f["folder"] == fid and f["size"] > 0
    assert c.get("/api/files/raw", params={"path": f["path"], "folder": f["folder"]}, headers=h).status_code == 200


def test_si_el_turno_falla_los_archivos_no_se_pierden():
    from app.control_plane.code_threads import ThreadRunner
    notas, estados = [], []
    store = SimpleNamespace(add_message=lambda tid, a, t="", **k: notas.append((a, t, k.get("data"))),
                            update=lambda tid, **k: estados.append(k), open_decision=lambda tid: None)
    r = ThreadRunner.__new__(ThreadRunner)
    r.store = store
    ev = [{"type": "output_created", "path": "a.md", "size": 1, "folder": "f"}]
    for st in ("done", "error", "cancelled"):
        notas.clear()
        r._observe({"id": "t", "state": "working"}, SimpleNamespace(id="j", status=st, result={"text": ""}, error="se cayó", events=ev))
        assert [d["files"] for _a, _t, d in notas if d and d.get("files")] == [[{"path": "a.md", "size": 1, "folder": "f"}]], st


