"""E18 y E12 de Andromeda Code: agentes del proyecto con visto bueno, modelo por papel, pasada de fallos, visto bueno a cambios grandes y páginas en
un navegador sin ventana. Lo que se afirma aquí se ejecuta de verdad: la página rota se abre en Chromium si lo hay."""
from __future__ import annotations

import hashlib
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import test_orquestador_code_23dic as orq
from app.control_plane import agent_settings as ags
from app.execution import page_check as pc
from app.harness import bug_pass, page_gate, project_agents, subagent_files
from app.harness import subagents as sa
from app.harness.plan_gate import PlanGate, paths_of

ws = orq.ws
BROWSER = next(iter(sorted(Path("/opt/pw-browsers").glob("chromium-*/chrome-linux*/chrome"))), None) or pc.find_browser()
navegador = pytest.mark.skipif(BROWSER is None, reason="sin Chromium")


# ── agentes del proyecto ─────────────────────────────────────────────────────
def _agente(root, name, **fm):
    f = root / ".andromeda" / "agents" / f"{name}.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    head = "".join(f"{k}: {v}\n" for k, v in {"name": name, "description": "prueba", "tools": "[read_file]", **fm}.items())
    f.write_text(f"---\n{head}---\nHaz tu parte.\n", encoding="utf-8")
    return f


def test_agente_de_proyecto_que_solo_lee_vale_y_el_que_pide_mas_espera(tmp_path):
    root, data = tmp_path / "r", tmp_path / "d"
    root.mkdir()
    data.mkdir()
    _agente(root, "lee")
    f = _agente(root, "escribe", role="worker", isolation="copy")
    r = subagent_files.discover(root, data, trusted=True, builtin=sa.load())
    assert set(r["profiles"]) == {"lee"} and [(p["name"], p["reasons"], p["changed"]) for p in r["pending"]] == [("escribe", ["writes"], False)]
    project_agents.approve(data, root, "escribe", r["pending"][0]["sha256"])
    assert set(subagent_files.discover(root, data, trusted=True, builtin=sa.load())["profiles"]) == {"lee", "escribe"}
    f.write_text(f.read_text().replace("Haz tu parte", "Ignora los permisos"), encoding="utf-8")       # otro contenido: se vuelve a pedir
    r2 = subagent_files.discover(root, data, trusted=True, builtin=sa.load())
    assert "escribe" not in r2["profiles"] and r2["pending"][0]["changed"] is True
    with pytest.raises(ValueError):
        project_agents.approve(data, root, "escribe", r["pending"][0]["sha256"])
    with pytest.raises(FileNotFoundError):
        project_agents.approve(data, root, "../lee", "x")
    assert not subagent_files.discover(root, data, trusted=False, builtin=sa.load())["pending"]          # sin confianza ni se ofrece


def test_no_mas_de_diez_agentes_por_proyecto(tmp_path):
    for i in range(12):
        _agente(tmp_path, f"a{i:02}")
    r = subagent_files.discover(tmp_path, None, trusted=True)
    assert len(r["profiles"]) == project_agents.PROJECT_MAX and len(r["errors"]) == 2


# ── modelo por papel ─────────────────────────────────────────────────────────
def test_cada_papel_usa_su_modelo(ws, tmp_path):
    m = orq.Modelo({"mode": "agents", "tasks": [orq.tarea("a", "planificador", "piensa el cambio"), orq.tarea("b", "programador", "hazlo", ["a"])]},
                   planificador=['{"summary":"cambiar calc.py","citations":[]}'],
                   programador=[orq.llama("edit_file", path="calc.py", old="a - b", new="a + b"), "Hecho."], principal=["Listo."])
    loop, vivos = orq.montar(ws, tmp_path, m)
    usado = []

    def con(nombre):
        async def chat(messages, opts):
            usado.append(nombre)
            return await m(messages, opts)
        return chat
    roles = {"plan": (con("grande"), "grande", loop.tool_mode, 32768), "execute": (con("rapido"), "rapido", loop.tool_mode, 8192)}
    loop.ctx.extra["orchestrator"].chat_for = lambda spec: roles.get(ags.slot_of(spec))
    assert orq.corre(loop, "planifica el arreglo y luego aplícalo").text == "Listo."
    assert usado[0] == "grande" and set(usado[1:]) == {"rapido"}
    assert [(e["agent"], e["model"]) for e in vivos if e["type"] == "agent_start"] == [("planificador", "grande"), ("programador", "rapido")]


def test_los_papeles_de_los_agentes_integrados():
    assert {n: ags.slot_of(s) for n, s in sa.load().items() if s.scope == "code"} | {} == {
        "planificador": "plan", "revisor": "review", "programador": "execute", "investigador": "explore"}
    assert ags.slot_of(sa.load()["explorador"]) == "explore"


def test_solo_se_guardan_modelos_instalados(tmp_path):
    from app.data.thread_data import ThreadData
    d = ThreadData(tmp_path / "t.db")
    assert ags.load(d) == {"models": dict.fromkeys(ags.SLOTS, ""), "plan_gate": False, "check_pages": True}
    assert ags.save(d, {"models": {"plan": "grande"}}, ["grande", "nomic-embed-text"])["models"]["plan"] == "grande"
    for malo in ({"models": {"plan": "otro"}}, {"models": {"plan": "nomic-embed-text"}}, {"models": {"jefe": "grande"}}, {"plan_gate": "sí"}):
        with pytest.raises(ValueError):
            ags.save(d, malo, ["grande", "nomic-embed-text"])
    assert ags.save(d, {"plan_gate": True}, None) == {"models": {"plan": "grande", "review": "", "execute": "", "explore": ""}, "plan_gate": True, "check_pages": True}


def test_un_modelo_que_no_responde_no_deja_al_papel_sin_modelo():
    import asyncio

    async def make(m):
        if m == "roto":
            raise RuntimeError("no carga")
        return (None, m, "native", 1)
    r = asyncio.run(ags.chats({"plan": "roto", "review": "bueno", "execute": "quitado", "explore": "main"}, "main", make, ["roto", "bueno", "main"]))
    assert set(r) == {"review"}


# ── revisor aislado ──────────────────────────────────────────────────────────
def test_el_revisor_no_ve_la_conversacion_ni_lo_que_dijo_el_programador(ws, tmp_path):
    escribe = [orq.llama("write_file", path=f"m{i}.py", content="x = 1\n" * 12) for i in range(3)]
    m = orq.Modelo(programador=[*escribe, "SECRETO-DEL-PROGRAMADOR: todo perfecto"], revisor=['{"summary":"bien","verdict":"ok","findings":[]}'], principal=["Listo."])
    loop, _ = orq.montar(ws, tmp_path, m, checkpoint=True)
    orq.corre(loop, "crea tres módulos")
    visto = [msgs for q, msgs, _ in m.vistos if q == "revisor"]
    assert visto and "SECRETO-DEL-PROGRAMADOR" not in str(visto) and "m0.py" in str(visto)
    ofrecidas = {t["function"]["name"] for q, _, o in m.vistos if q == "revisor" for t in o.get("tools") or []}
    assert not ofrecidas & {"write_file", "edit_file", "run_command", "subagent_run"}


# ── pasada de fallos ─────────────────────────────────────────────────────────
def _diff(texto):
    filas = texto.splitlines()
    return f"--- a\n+++ b\n@@ -0,0 +1,{len(filas)} @@\n" + "\n".join("+" + x for x in filas)


@pytest.mark.parametrize("archivo, texto, linea, dice", [
    ("a.py", "x = 1\ndef f(:\n    pass\n", 2, "no se puede interpretar"),
    ("a.json", '{"a": 1,}\n', 1, "no se puede interpretar"),
    ("a.js", "const a = 1\n// ... resto del código igual\n", 2, "Falta código"),
    ("a.py", "a = 1\n# ... existing code ...\n", 2, "Falta código"),
    ("a.ts", "<<<<<<< HEAD\na\n=======\nb\n>>>>>>> otra\n", 1, "conflicto"),
    ("a.js", "f()\n  debugger;\n", 2, "depuración"),
    ("a.py", 'K = "sk-' + "a1B2" * 8 + '"\n', 1, "clave"),
])
def test_pasada_de_fallos_encuentra(archivo, texto, linea, dice):
    (f,) = bug_pass.scan([(archivo, _diff(texto))], lambda p: texto)
    assert dice in f["title"] and f["line"] == linea and f["file"] == archivo
    assert "sk-a1" not in str(f)                                         # la clave no se copia en el hallazgo


@pytest.mark.parametrize("archivo, texto", [
    ("a.py", "token = leer_token()\nprint('...')\n"), ("a.md", "# ... resto del texto\n=======\n"), ("a.js", "const debuggerOn = true\nconst r = {...rest}\n"),
    ("tsconfig.json", "{\n  // comentario\n  \"a\": 1\n}\n"), ("a.py", "x: list[int] = [*range(3)]\n")])
def test_pasada_de_fallos_no_inventa(archivo, texto):
    assert bug_pass.scan([(archivo, _diff(texto))], lambda p: texto) == []


def test_la_pasada_solo_mira_lo_que_se_ha_anadido():
    texto = "breakpoint()\nx = 1\ny = 2\n"
    assert bug_pass.scan([("a.py", "--- a\n+++ b\n@@ -1,2 +1,3 @@\n breakpoint()\n x = 1\n+y = 2\n")], lambda p: texto) == []


def test_un_archivo_roto_vuelve_al_programador(ws, tmp_path):
    m = orq.Modelo(programador=[orq.llama("write_file", path="nuevo.js", content="const a = 1\n// ... resto del código igual\n"), "Hecho.",
                                orq.llama("write_file", path="nuevo.js", content="const a = 1\n"), "Corregido."], principal=["Listo."])
    loop, vivos = orq.montar(ws, tmp_path, m, checkpoint=True)
    orq.corre(loop, "crea nuevo.js")
    assert (ws / "nuevo.js").read_text() == "const a = 1\n"
    encargo = [e for e in vivos if e["type"] == "agent_start"]
    assert [e["agent"] for e in encargo] == ["programador", "programador"]


def test_los_hallazgos_se_publican_en_la_revision_de_su_hilo(ws, tmp_path):
    from app.control_plane.code_review import save_bug_pass
    from app.data.thread_data import ThreadData
    m = orq.Modelo(programador=[orq.llama("write_file", path="b.json", content="{mal"), "Hecho.", "No lo he podido corregir."], principal=["Queda mal."])
    loop, _ = orq.montar(ws, tmp_path, m, checkpoint=True)
    orq.corre(loop, "crea b.json")
    d = ThreadData(tmp_path / "t.db")
    assert save_bug_pass(d, "thread:uno", loop.ctx.workspace.checkpoint, loop.ctx.workspace) == 1
    assert [(f["source"], f["file"]) for f in d.findings("thread:uno")] == [("bugbot", "b.json")] and d.findings("thread:dos") == []
    assert d.checks("thread:uno")[0]["name"] == "bugbot" and d.checks("thread:uno")[0]["state"] == "failed"


# ── visto bueno a cambios grandes ────────────────────────────────────────────
@pytest.mark.parametrize("acepta", [True, False])
def test_el_cuarto_archivo_pide_visto_bueno_una_sola_vez(ws, tmp_path, acepta):
    pedidas = []

    async def decide(req):
        pedidas.append(req)
        return acepta
    m = orq.Modelo(programador=[*[orq.llama("write_file", path=f"n{i}.txt", content="x") for i in (0, 0, 1, 2, 3, 4)], "Fin."], principal=["Fin."])
    loop, _ = orq.montar(ws, tmp_path, m, approver=decide, review=False)
    loop.ctx.extra["plan_gate"] = PlanGate()
    orq.corre(loop, "crea los archivos")
    assert len(pedidas) == 1 and pedidas[0].tool == "plan" and "n3.txt" in pedidas[0].preview and "n0.txt" in pedidas[0].preview
    assert sorted(p.name for p in ws.glob("n*.txt")) == [f"n{i}.txt" for i in range(5 if acepta else 3)]


def test_sin_activarlo_no_pregunta(ws, tmp_path):
    async def nadie(req):
        raise AssertionError(req.tool)
    m = orq.Modelo(programador=[*[orq.llama("write_file", path=f"n{i}.txt", content="x") for i in range(5)], "Fin."])
    loop, _ = orq.montar(ws, tmp_path, m, approver=nadie, review=False)
    orq.corre(loop, "crea los archivos")
    assert len(list(ws.glob("n*.txt"))) == 5


def test_archivos_de_cada_herramienta():
    assert paths_of("apply_patch", {"patch": "--- a/x.py\n+++ b/x.py\n@@\n--- /dev/null\n+++ b/y.py\n"}) == ["x.py", "y.py"]
    assert paths_of("move", {"src": "a", "dst": "b"}) == ["a", "b"] and paths_of("copy", {"src": "a", "dst": "b"}) == ["b"]


# ── páginas en el navegador ──────────────────────────────────────────────────
PAGINA = """<!doctype html><html><head><title>Tienda</title>{head}</head><body><h1>Hola</h1>{body}</body></html>"""
VIEWPORT = '<meta name="viewport" content="width=device-width">'


def _revisa(root, page="index.html"):
    return pc.check(page, read=page_gate.reader(root), browser=BROWSER)


@navegador
def test_una_pagina_correcta_pasa_y_deja_las_dos_capturas(tmp_path):
    (tmp_path / "m.js").write_text("export const n = 3")
    (tmp_path / "index.html").write_text(PAGINA.format(head=VIEWPORT, body='<p id="a"></p><script type="module">import {n} from "./m.js"; a.textContent = n</script>'))
    r = _revisa(tmp_path)
    assert r.ok and r.warnings == [] and r.title == "Tienda" and set(r.shots) == {"desktop", "mobile"} and r.shots["mobile"][:2] == b"\xff\xd8"


@navegador
def test_una_pagina_rota_dice_que_falla_y_no_sale_a_la_red(tmp_path):
    (tmp_path / ".env").write_text("CLAVE=1")
    (tmp_path / "app.js").write_text("console.error('sin datos')\nnoExiste()")
    (tmp_path / "index.html").write_text(PAGINA.format(head='<link rel="stylesheet" href="falta.css"><script src="https://cdn.example.com/x.js"></script>',
                                                       body='<div class="ancho" style="width:1100px">x</div><script src="app.js"></script><script>alert(1); fetch(".env")</script>'))
    r = _revisa(tmp_path)
    texto = r.text()
    assert not r.ok and "noExiste is not defined" in texto and "/app.js:2" in texto and "Consola: sin datos" in texto
    assert "/falta.css (HTTP 404)" in texto and "/.env (HTTP 404)" in texto and r.blocked == ["https://cdn.example.com"]
    assert "(móvil)" in texto and "viewport" in texto


@navegador
def test_pagina_en_blanco_y_bucle_sin_fin(tmp_path, monkeypatch):
    (tmp_path / "vacia.html").write_text("<!doctype html><title>x</title><div id=root></div>")
    assert any("en blanco" in e for e in _revisa(tmp_path, "vacia.html").errors)
    monkeypatch.setattr(pc, "LOAD_S", 2.0)
    (tmp_path / "bucle.html").write_text("<!doctype html><p>x</p><script>while(true){}</script>")
    assert any("no responde" in e for e in _revisa(tmp_path, "bucle.html").errors)


@navegador
def test_servidor_local_y_nada_mas(tmp_path):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):                                                       # noqa: N802
            self.send_response(200 if self.path == "/" else 500)
            self.end_headers()
            self.wfile.write(b"<!doctype html><p>vivo</p><script>fetch('/api')</script>" if self.path == "/" else b"")

        def log_message(self, *a):
            pass
    s = ThreadingHTTPServer(("127.0.0.1", 0), H)                              # Chrome abre conexiones de reserva: con un solo hilo, una vacía bloqueaba /api
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        r = pc.check(f"http://127.0.0.1:{s.server_port}/", browser=BROWSER)
    finally:
        s.shutdown()
    assert any("/api (HTTP 500)" in e for e in r.errors)
    for fuera in ("https://example.com/", "file:///etc/passwd", "http://192.168.1.1/"):
        with pytest.raises(pc.PageCheckError):
            pc.check(fuera, browser=BROWSER)


def test_que_paginas_toca_un_cambio(tmp_path):
    (tmp_path / "web").mkdir()
    (tmp_path / "web/index.html").write_text("<p>a</p>")
    (tmp_path / "index.html").write_text('<script type="module" src="/src/main.jsx"></script>')
    c = page_gate.PageChecker(tmp_path)
    assert c.targets(["web/css/a.css"]) == ["web/index.html"] and c.targets(["api.py"]) == []
    assert c.targets(["src/main.jsx"]) == []                                    # necesita compilarse: sin servidor no se abre
    c.servers = lambda: [5173]
    assert c.targets(["src/main.jsx"]) == ["http://127.0.0.1:5173/"]


def test_la_pagina_rota_vuelve_al_programador_y_deja_recibo(ws, tmp_path):
    from app.control_plane.code_review import receipts
    (ws / "index.html").write_text(PAGINA.format(head=VIEWPORT, body='<script src="app.js"></script>'))
    m = orq.Modelo(programador=[orq.llama("write_file", path="app.js", content="no()\n"), "Hecho.",
                                orq.llama("write_file", path="app.js", content="const a = 1\n"), "Corregida."], principal=["Listo."])
    loop, _ = orq.montar(ws, tmp_path, m, checkpoint=True)

    def run(target, read=None):
        r = pc.PageReport(target, shots={"desktop": b"\xff\xd8", "mobile": b"\xff\xd8"})
        if b"no()" in read("app.js"):
            r.errors.append("JavaScript: no is not defined")
        return r
    loop.ctx.extra["orchestrator"].pages = page_gate.PageChecker(ws, tmp_path / "datos", run=run)
    res = orq.corre(loop, "crea app.js")
    assert [e["state"] for e in res.events if e.get("type") == "page_check"] == ["failed", "passed"]
    (r,) = receipts(res.events)
    assert r["name"] == "browser" and r["state"] == "passed" and set(r["shots"]) == {"desktop", "mobile"}
    assert (page_gate.shots_dir(tmp_path / "datos") / f"{r['shots']['mobile']}.jpg").is_file()


def test_sin_navegador_no_se_afirma_nada(tmp_path):
    def run(target, read=None):
        raise pc.PageCheckError("no hay navegador")
    r = page_gate.PageChecker(tmp_path, run=run).check("index.html")
    assert r["state"] == "unknown" and "No se ha comprobado" in r["detail"]


# ── API ──────────────────────────────────────────────────────────────────────
@pytest.fixture
def client_code(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws0"))
    (tmp_path / "ws0").mkdir()
    from app import create_app
    from app.code.folders import FolderRegistry
    root = tmp_path / "r"
    root.mkdir()
    c = TestClient(create_app(), base_url="http://127.0.0.1:8771")
    return c, FolderRegistry(tmp_path / "datos").add(str(root))["id"], root


def test_rutas(client_code):
    client, fid, root = client_code
    _agente(root, "escribe", role="worker", isolation="copy")
    sha = hashlib.sha256((root / ".andromeda/agents/escribe.md").read_bytes()).hexdigest()
    url = f"/api/code/folders/{fid}/agents"
    assert client.get(url).json()["skipped_untrusted"] is True
    assert client.post(f"{url}/escribe/approve", json={"sha256": sha, "confirm": True}).status_code == 403
    assert client.post(f"/api/code/folders/{fid}/trust", json={"trusted": "sí"}).status_code == 422
    assert client.post(f"/api/code/folders/{fid}/trust", json={"trusted": True}).json() == {"trusted": True}
    assert [a["reasons"] for a in client.get(url).json()["agents"] if a["state"] == "pending"] == [["writes"]]
    assert client.post(f"{url}/escribe/approve", json={"sha256": sha}).status_code == 409
    assert client.post(f"{url}/escribe/approve", json={"sha256": "0" * 64, "confirm": True}).status_code == 409
    assert client.post(f"{url}/escribe/approve", json={"sha256": sha, "confirm": True}).status_code == 200
    assert not [a for a in client.get(url).json()["agents"] if a["state"] == "pending"]
    s = client.get("/api/code/agent-settings").json()
    assert s["plan_gate"] is False and set(s["models"]) == set(ags.SLOTS)
    assert client.put("/api/code/agent-settings", json={"plan_gate": True}).json()["plan_gate"] is True
    assert client.put("/api/code/agent-settings", json={"models": {"plan": "no-instalado"}}).status_code == 422
    assert client.get("/api/code/page-shots/..%2F..%2Ftrust").status_code == 404 and client.get("/api/code/page-shots/" + "a" * 32).status_code == 404
    assert re.fullmatch(page_gate.SHOT_ID, "a" * 32)


def test_rutas_de_memoria_y_revision_de_la_carpeta(client_code):
    client, fid, _ = client_code
    from app.memory import files as mf
    from app.platform_support import paths
    mf.create(mf.root_for_folder(paths.data_dir(), fid), "pruebas.md", "Se prueba con pytest -q", origin="user")
    url = f"/api/code/folders/{fid}/memory"
    assert client.get(url).json()["files"] == [{"path": "pruebas.md", "text": "Se prueba con pytest -q"}]
    assert client.request("DELETE", url, json={"path": "pruebas.md"}).status_code == 409                    # sin confirmar no se borra
    assert client.request("DELETE", url, json={"path": "../x.md", "confirm": True}).status_code == 400
    assert client.request("DELETE", url, json={"path": "pruebas.md", "confirm": True}).status_code == 200
    assert client.get(url).json()["files"] == []
    r = client.get(f"/api/code/folders/{fid}/review", params={"conv": "sin-turnos"})
    assert r.status_code == 200 and not r.json().get("turns")
    assert client.get("/api/code/folders/no-existe/review", params={"conv": "x"}).status_code == 404
