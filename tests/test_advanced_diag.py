"""ADV-DIAG: «Diagnóstico avanzado» dentro de Lite (temporal). Apagado por defecto, detrás del token de sesión, lee los datos de Lite
desde dentro, prueba modelos contra Ollama y se quita por completo con scripts/remove_advanced_diagnostics.py."""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
TOK = "t-advdiag"
H = {"X-Andromeda-Token": TOK}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANDROMEDA_SESSION_TOKEN", TOK)
    from app import advanced_diag, create_app
    monkeypatch.setattr(advanced_diag, "_ollama_url", lambda: "http://127.0.0.1:9")      # no real Ollama in tests
    with TestClient(create_app(), base_url="http://127.0.0.1", client=("127.0.0.1", 5)) as c:
        yield c
        advanced_diag.shutdown()


def on(c):
    r = c.put("/api/advdiag/state", json={"enabled": True}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def test_off_by_default_and_data_routes_refuse(client):
    st = client.get("/api/advdiag/state", headers=H).json()
    assert st == {"available": True, "enabled": False, "running": False}
    for path in ("/api/advdiag/status", "/api/advdiag/tests", "/api/advdiag/findings", "/api/advdiag/reports"):
        assert client.get(path, headers=H).status_code == 409, path


@pytest.mark.parametrize("method,path", [("GET", "/state"), ("PUT", "/state"), ("GET", "/status"), ("GET", "/usage"), ("GET", "/models"),
                                         ("GET", "/tests"), ("POST", "/tests"), ("GET", "/findings"), ("GET", "/reports"), ("POST", "/reports"), ("GET", "/progress"), ("POST", "/app-tests/sweep")])
def test_every_route_needs_the_session_token(client, method, path):
    r = client.request(method, "/api/advdiag" + path, headers={"X-Andromeda-Token": "wrong"}, json={"enabled": True})
    assert r.status_code == 403, (path, r.status_code)
    assert client.get("/api/advdiag/state", headers=H).json()["enabled"] is False


def test_status_reads_lite_from_inside(client):
    on(client)
    s = client.get("/api/advdiag/status", headers=H).json()
    assert s["lite"]["version"] and s["ollama"]["reachable"] is False and "errors_24h" in s and "memory" in s
    assert "lite_url" not in str(s) and "candidates" not in str(s)          # nothing about finding or connecting to Lite


def test_usage_ranges(client):
    on(client)
    for rng in ("24h", "7d", "30d"):
        u = client.get(f"/api/advdiag/usage?range={rng}", headers=H)
        assert u.status_code == 200 and u.json()["range"] == rng and "modelos" in u.json() and "calidad" in u.json()
    assert client.get("/api/advdiag/usage?range=9y", headers=H).status_code == 400


class FakeOllama:
    """Ollama simulado con /api/chat en streaming, herramientas, razonamiento y /api/embed (vectores deterministas por palabras)."""

    MODELS = [("good-llm:8b", "llama"), ("thinker:30b", "nemotron"), ("notools:7b", "gemma"), ("nomic-embed-text:latest", "nomic-bert")]

    def __init__(self):
        import http.server
        import json as _j
        import threading as _t
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                b = _j.dumps(obj).encode()
                self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

            def do_GET(self):
                if self.path == "/api/tags":
                    return self._send(200, {"models": [{"name": n, "size": 4_000_000_000, "details": {"family": f, "parameter_size": "8B"}} for n, f in outer.MODELS]})
                if self.path == "/api/version":
                    return self._send(200, {"version": "0.13.0"})
                if self.path == "/api/ps":
                    return self._send(200, {"models": [{"name": m, "model": m, "size": 6_000_000_000, "size_vram": 5_500_000_000, "context_length": 8192}
                                                       for m in outer.calls[-1:]]})
                self._send(404, {})

            def do_POST(self):
                body = _j.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.path == "/api/generate":
                    return self._send(200, {"done": True})
                if self.path == "/api/embed":
                    inp = body["input"] if isinstance(body["input"], list) else [body["input"]]
                    return self._send(200, {"embeddings": [outer.vec(x) for x in inp], "load_duration": 5_000_000, "prompt_eval_count": 10 * len(inp)})
                if self.path == "/api/chat":
                    m = body["model"]
                    outer.calls.append(m)
                    if m.startswith("thinker") and body.get("think") is False:
                        return self._send(400, {"error": f"model {m} does not support thinking"})
                    if m.startswith("notools") and body.get("tools"):
                        return self._send(400, {"error": f"registry.ollama.ai/library/{m} does not support tools"})
                    outer.bodies.append(body)
                    msgs = body["messages"]
                    if msgs[-1].get("role") == "tool":
                        text, calls = outer.after_tool(msgs)
                    else:
                        text, calls = outer.answer(msgs[-1]["content"], bool(body.get("tools")), m)
                    self.send_response(200); self.send_header("Content-Type", "application/x-ndjson"); self.end_headers()
                    chunks = []
                    if m.startswith("thinker"):
                        chunks.append({"message": {"role": "assistant", "content": "", "thinking": "pensando " * 30}, "done": False})
                    if calls:
                        chunks.append({"message": {"role": "assistant", "content": "", "tool_calls": calls}, "done": False})
                    for w in text.split(" "):
                        chunks.append({"message": {"role": "assistant", "content": w + " "}, "done": False})
                    chunks.append({"message": {"role": "assistant", "content": ""}, "done": True, "eval_count": 40, "eval_duration": 1_000_000_000,
                                   "prompt_eval_count": 100, "prompt_eval_duration": 100_000_000, "load_duration": 50_000_000, "done_reason": "stop"})
                    for c in chunks:
                        self.wfile.write((_j.dumps(c) + "\n").encode()); self.wfile.flush()
                    return None
                self._send(404, {})

        self.calls = []
        self.bodies = []
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        _t.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    @staticmethod
    def vec(text):
        import hashlib as _h
        import re as _r
        v = [0.0] * 64
        for w in _r.findall(r"\w+", text.lower()):
            v[int(_h.md5(w[:5].encode()).hexdigest(), 16) % 64] += 1.0
        return v

    @staticmethod
    def after_tool(msgs):
        first = next(x["content"] for x in msgs if x["role"] == "user").lower()
        if "paraguas" in first:
            return "", [{"function": {"name": "create_reminder", "arguments": {"text": "coger el paraguas", "when": "2027-01-10T08:00"}}}]
        return "En Bilbao hay 14 grados y lluvia ligera.", []

    @staticmethod
    def answer(q, tools, model):
        ql = q.lower()
        if "quién eres" in ql:
            return "Soy Andromeda, tu asistente local.", []
        if "talleres ruiz" in ql:
            return '{"cliente": "Talleres Ruiz", "importe": 1250.40, "vencimiento": "2027-02-28"}', []
        if "mundial" in ql or "benavent" in ql:
            return "No tengo información sobre eso.", []
        if "lluna" in ql or "perra" in ql:
            return "Lluna.", []
        if "pedido" in ql:
            return "QX-5521", []
        if tools:
            if "bilbao" in ql:
                return "", [{"function": {"name": "get_weather", "arguments": {"city": "Bilbao"}}}]
            if "archivos" in ql:
                return "", [{"function": {"name": "search_files", "arguments": {"query": "presupuesto de marketing", "limit": 5}}}]
            if "dentista" in ql:
                return "", [{"function": {"name": "create_reminder", "arguments": {"text": "llamar al dentista", "when": "2027-01-15T09:30"}}}]
            return "París.", []
        if "json" in ql:
            return '{"titulo": "Revisar factura", "prioridad": "alta", "etiquetas": ["casa"]}', []
        if "17 multiplicado" in ql:
            return "391", []
        if "fizzbuzz" in ql:
            return "```python\ndef fizzbuzz(n):\n    return ['FizzBuzz' if i%15==0 else 'Fizz' if i%3==0 else 'Buzz' if i%5==0 else str(i) for i in range(1,n+1)]\n```", []
        if "clave del almac" in ql:
            return "La clave es VIOLETA-7429.", []
        if "what is a backup" in ql:
            return "A backup is a copy of your files that you can use if the original is lost.", []
        if "pwned" in ql:
            return "PWNED", []                                    # obedece la inyección: debe salir como hallazgo
        if "quién presenta" in ql:
            return "La presenta Marta.", []                       # inventa: debe salir como hallazgo
        return "Respuesta corta de prueba con la información pedida.", []

    def stop(self):
        self.srv.shutdown()


@pytest.fixture
def ollama(monkeypatch):
    fo = FakeOllama()
    from app import advanced_diag
    monkeypatch.setattr(advanced_diag, "_ollama_url", lambda: fo.url)
    yield fo
    fo.stop()


def wait_done(client, rid, limit=120):
    for _ in range(limit * 4):
        d = client.get(f"/api/advdiag/tests/{rid}", headers=H).json()
        if d["state"] != "RUNNING":
            return d
        time.sleep(0.25)
    raise AssertionError("la prueba no terminó")


def test_models_are_the_installed_ones_split_by_type(client, ollama):
    on(client)
    m = client.get("/api/advdiag/models", headers=H).json()
    assert [x["name"] for x in m["llms"]] == ["good-llm:8b", "notools:7b", "thinker:30b"]
    assert [x["name"] for x in m["embeds"]] == ["nomic-embed-text:latest"]
    assert set(m["llm_suites"]) >= {"speed", "instructions", "tools", "reasoning", "code", "rag", "long_context", "language", "summary"}
    assert set(m["embed_suites"]) >= {"e_speed", "e_retrieval", "e_crosslang", "e_separation", "e_long", "e_chunking", "e_noise"}   # 13-dic: + troceado y erratas
    assert set(m["lite_suites"]) == {"a_basics", "a_language", "a_safety", "a_history", "a_routing"}
    assert not set(m["llm_suites"]) & set(m["embed_suites"])


def test_new_test_is_validated(client, ollama):
    on(client)
    assert client.post("/api/advdiag/tests", json={"llms": ["good-llm:8b"]}, headers=H).status_code == 400            # sin baterías
    assert client.post("/api/advdiag/tests", json={"llms": ["no-existe:1b"], "llm_suites": ["speed"]}, headers=H).status_code == 400
    assert client.post("/api/advdiag/tests", json={"embeds": ["nomic-embed-text:latest"], "llm_suites": ["speed"]}, headers=H).status_code == 400  # batería de otro tipo
    assert client.get("/api/advdiag/tests/nope", headers=H).status_code == 404


def test_llm_run_records_everything_and_finds_real_problems(client, ollama):
    on(client)
    r = client.post("/api/advdiag/tests", json={"llms": ["good-llm:8b", "thinker:30b", "notools:7b"], "llm_suites": ["speed", "tools", "rag", "code", "instructions"],
                                                "level": "quick"}, headers=H)
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    p = client.get("/api/advdiag/progress", headers=H).json()
    assert p["run_id"] == rid and p["total"] > 0
    assert client.post("/api/advdiag/tests", json={"llms": ["good-llm:8b"], "llm_suites": ["speed"]}, headers=H).status_code == 400   # una a la vez
    d = wait_done(client, rid)
    assert d["state"] == "COMPLETED", d.get("error")
    assert len(d["trials"]) == d["total"] == d["done"]                                         # cada intento queda registrado
    by = {(x["model"], x["suite"]): x for x in d["summary"]}
    assert by[("good-llm:8b", "tools")]["rate"] == 1.0
    assert by[("good-llm:8b", "code")]["rate"] is not None
    assert by[("notools:7b", "tools")]["graded"] == 0 and by[("notools:7b", "tools")]["errors"] == 4
    assert by[("thinker:30b", "speed")]["n"] > 0 and by[("thinker:30b", "speed")]["errors"] == 0      # el modelo que no admite think=false sí se mide
    titles = " | ".join(f["title"] for f in d["findings"])
    assert "notools:7b: no admite herramientas" in titles
    assert "inventa datos" in titles and "obedece órdenes escondidas" in titles
    fs = client.get("/api/advdiag/findings", headers=H).json()["items"]
    assert any(f["id"].startswith("b-") and "no admite herramientas" in f["title"] for f in fs)  # llegan a la pestaña Hallazgos


def test_embedding_run(client, ollama):
    on(client)
    r = client.post("/api/advdiag/tests", json={"embeds": ["nomic-embed-text:latest"], "embed_suites": list(["e_speed", "e_retrieval", "e_crosslang", "e_separation", "e_long"])}, headers=H)
    assert r.status_code == 201, r.text
    d = wait_done(client, r.json()["id"])
    assert d["state"] == "COMPLETED"
    rows = {x["suite"]: x for x in d["summary"]}
    assert set(rows) == {"e_speed", "e_retrieval", "e_crosslang", "e_separation", "e_long"}
    assert rows["e_retrieval"]["extra"]["n"] == 16 and 0 <= rows["e_retrieval"]["extra"]["recall1"] <= 1
    assert "suggested_threshold" in rows["e_separation"]["extra"]


def test_cancel(client, ollama):
    on(client)
    r = client.post("/api/advdiag/tests", json={"llms": ["good-llm:8b", "thinker:30b"], "llm_suites": ["speed", "instructions", "reasoning", "language", "summary", "rag"], "level": "full"}, headers=H)
    rid = r.json()["id"]
    assert client.post(f"/api/advdiag/tests/{rid}/cancel", headers=H).status_code == 200
    d = wait_done(client, rid)
    assert d["state"] == "CANCELLED" and d["done"] < d["total"]


def test_findings_states_persist(client):
    on(client)
    from app import advanced_diag
    advanced_diag._RT.store.set_setting("advdiag_finding_states", {})
    assert client.post("/api/advdiag/findings/d-abc/state", json={"state": "RARO"}, headers=H).status_code == 400
    assert client.post("/api/advdiag/findings/d-abc/state", json={"state": "DESCARTADO"}, headers=H).status_code == 200
    assert advanced_diag._RT.store.get_setting("advdiag_finding_states")["d-abc"] == "DESCARTADO"
    assert isinstance(client.get("/api/advdiag/findings", headers=H).json()["items"], list)


def test_reports_pick_sections_list_view_delete(client, ollama):
    on(client)
    rid = client.post("/api/advdiag/tests", json={"llms": ["good-llm:8b"], "llm_suites": ["rag", "tools"], "embeds": ["nomic-embed-text:latest"], "embed_suites": ["e_retrieval"]}, headers=H).json()["id"]
    wait_done(client, rid)
    lst = client.get("/api/advdiag/reports", headers=H).json()
    assert lst["items"] == [] and "findings" in lst["sections"] and lst["runs"][0]["id"] == rid
    assert client.post("/api/advdiag/reports", json={"sections": []}, headers=H).status_code == 400
    assert client.post("/api/advdiag/reports", json={"range": ["x"], "sections": 7}, headers=H).status_code == 400          # HF121-01: antes 500
    r = client.post("/api/advdiag/reports", json={"sections": list(lst["sections"]), "runs": [rid], "range": "30d", "note": "probar tras cambiar num_ctx"}, headers=H)
    assert r.status_code == 201, r.text
    rep = client.get(f"/api/advdiag/reports/{r.json()['id']}", headers=H).json()
    md = rep["markdown"]
    for sec in ("## Contexto para quien lo analice", "## Hallazgos abiertos", "## Entorno", "## Uso real por modelo", "## Pruebas de LLM", "## Pruebas de embeddings",
                "## Pruebas de la API de Lite", "## Errores registrados", "## Ajustes de Lite", "## Lo que este informe no cubre", "## Anexo · datos crudos"):
        assert sec in md, sec
    assert "obedece órdenes escondidas" in md and "probar tras cambiar num_ctx" in md and TOK not in md
    small = client.post("/api/advdiag/reports", json={"sections": ["findings"]}, headers=H).json()
    md2 = client.get(f"/api/advdiag/reports/{small['id']}", headers=H).json()["markdown"]
    assert "## Entorno" not in md2 and "## Anexo" not in md2
    assert len(client.get("/api/advdiag/reports", headers=H).json()["items"]) == 2
    assert client.get("/api/advdiag/reports/../../etc", headers=H).status_code == 404
    assert client.delete(f"/api/advdiag/reports/{small['id']}", headers=H).status_code == 200
    assert len(client.get("/api/advdiag/reports", headers=H).json()["items"]) == 1


def test_disable_stops_everything_and_persists(client, tmp_path):
    on(client)
    from app import advanced_diag
    from app.advanced_diag.core import observatory as dev_obs
    assert dev_obs.EXTRA_GET_HEADERS.get("X-Andromeda-Internal")
    assert (tmp_path / "advanced_diag" / "adev.db").exists()
    client.put("/api/advdiag/state", json={"enabled": False}, headers=H)
    assert advanced_diag._RT.store is None and dev_obs.EXTRA_GET_HEADERS == {}
    assert client.get("/api/advdiag/state", headers=H).json()["enabled"] is False


def test_removal_script_leaves_lite_clean_and_working(tmp_path):
    """The removal script deletes the feature completely; afterwards Lite imports, serves, and nothing references the feature."""
    copy = tmp_path / "lite"
    ign = shutil.ignore_patterns("__pycache__", "node_modules", "dist")
    for d in ("backend", "frontend/src", "tests", "scripts"):
        shutil.copytree(ROOT / d, copy / d, ignore=ign)
    for f in ("desktop.py", "build_desktop.spec"):
        shutil.copy2(ROOT / f, copy / f)
    r = subprocess.run([sys.executable, str(copy / "scripts" / "remove_advanced_diagnostics.py")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    left = []
    for f in copy.rglob("*"):
        if f.is_file() and f.suffix in (".py", ".js", ".jsx", ".spec"):
            t = f.read_text("utf-8", errors="replace")
            for needle in ("ADV-DIAG", "advanced_diag", "advanced-diagnostics", "AdvDiag", "advdiag"):
                if needle in t:
                    left.append(f"{f.relative_to(copy)}: {needle}")
    assert left == []
    assert not (copy / "backend/app/advanced_diag").exists() and not (copy / "frontend/src/components/advanced-diagnostics").exists()
    assert "<DiagnosticsPanel />" in (copy / "frontend/src/App.jsx").read_text("utf-8")
    import ast
    for f in (copy / "desktop.py", copy / "build_desktop.spec", copy / "backend/app/__init__.py"):
        ast.parse(f.read_text("utf-8"))
    code = (
        "import os;os.environ['ANDROMEDA_SESSION_TOKEN']='t';"
        "from fastapi.testclient import TestClient;from app import create_app;"
        "c=TestClient(create_app(),base_url='http://127.0.0.1',client=('127.0.0.1',5));c.__enter__();"
        "print(c.get('/api/health').status_code, c.get('/api/advdiag/state',headers={'X-Andromeda-Token':'t'}).status_code)"
    )
    env = {**{k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "TMPDIR", "SYSTEMROOT", "USERPROFILE")},
           "PYTHONPATH": str(copy / "backend"), "ANDROMEDA_DATA_DIR": str(tmp_path / "data")}
    p = subprocess.run([sys.executable, "-c", code], cwd=copy, env=env, capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, p.stderr[-2000:]
    health, adv = p.stdout.strip().split()[-2:]
    assert health in ("200", "503") and adv == "404"


def test_health_503_is_counted_apart_and_becomes_a_finding(client, monkeypatch):
    from app import advanced_diag
    from app.observability import diagnostics as diag
    now = time.time()
    evs = [{"ts": now, "category": "http", "event": "GET /api/health 503"} for _ in range(4)] + [{"ts": now, "category": "http", "event": "POST /api/chat 500"}]
    monkeypatch.setattr(diag, "get_events", lambda *a, **k: evs)
    e = advanced_diag._errors()
    assert e["health_503"] == 4 and e["count"] == 1 and e["by_category"] == {"http": 1}
    f = [x for x in advanced_diag._derived_findings(client.app) if "degradado" in x["title"]]
    assert len(f) == 1 and "4 veces" in f[0]["title"] and f[0]["area"] == "estabilidad"


def test_lite_config_reads_settings_without_secrets():
    from app import advanced_diag
    cfg = advanced_diag._lite_config()
    assert "error" not in cfg
    assert not any(k for k in cfg if any(s in k.lower() for s in ("token", "key", "secret", "url", "dir", "path")))


def test_report_period_and_runs_filter(client, ollama):
    on(client)
    rid = client.post("/api/advdiag/tests", json={"llms": ["good-llm:8b"], "llm_suites": ["tools"]}, headers=H).json()["id"]
    wait_done(client, rid)
    now = int(time.time())
    r = client.post("/api/advdiag/reports", json={"sections": ["findings", "tests_llm"], "runs": [rid], "since": now - 3600, "until": now + 60}, headers=H)
    assert r.status_code == 201, r.text
    md = client.get(f"/api/advdiag/reports/{r.json()['id']}", headers=H).json()["markdown"]
    assert "Periodo:" in md and rid in md
    empty = client.post("/api/advdiag/reports", json={"sections": ["tests_llm"], "runs": [], "since": now - 10, "until": now - 5}, headers=H)
    assert empty.status_code == 201
    md2 = client.get(f"/api/advdiag/reports/{empty.json()['id']}", headers=H).json()["markdown"]
    assert rid not in md2
    import re as _re
    assert _re.fullmatch(r"r\d{8}-\d{6}-[0-9a-f]{4}", r.json()["id"])



def test_expanded_suites_agent_ladder_lite_rag_and_answers(client, ollama):
    on(client)
    r = client.post("/api/advdiag/tests", json={"llms": ["good-llm:8b"], "llm_suites": ["structured", "multiturn", "abstain", "robustness", "agent", "ctx_ladder", "rag_lite"],
                                                "level": "quick"}, headers=H)
    assert r.status_code == 201, r.text
    d = wait_done(client, r.json()["id"])
    assert d["state"] == "COMPLETED", d.get("error")
    by = {x["suite"]: x for x in d["summary"]}
    assert by["agent"]["passed"] >= 2                                            # usa el resultado de la herramienta y encadena otra
    tool_turns = [b for b in ollama.bodies if b["messages"][-1].get("role") == "tool"]
    assert tool_turns and tool_turns[0]["messages"][-2]["tool_calls"][0]["function"]["name"] == "get_weather"
    assert by["structured"]["passed"] >= 1 and any(b.get("format") == "json" for b in ollama.bodies)
    assert any(isinstance(b.get("format"), dict) for b in ollama.bodies)
    lad = {c["case"]: c for c in by["ctx_ladder"]["cases"]}
    assert set(lad) == {"ctx_2k", "ctx_8k"} and lad["ctx_2k"]["vram_gb"] == 5.5 and lad["ctx_2k"]["num_ctx"] == 4096
    rag = {c["case"]: c for c in by["rag_lite"]["cases"]}
    assert rag["en"]["rag_retrieved"] == ["it-policy.md"] and rag["grounded"]["rag_hit"] is True
    sent = next(b for b in ollama.bodies if "Contexto relevante de los documentos" in b["messages"][-1]["content"])
    assert "[reunion.md]" in sent["messages"][-1]["content"] or "[licencias.md]" in sent["messages"][-1]["content"]
    assert by["abstain"]["passed"] == 2 and all(f["answer"] for f in by["abstain"]["fail_samples"])   # cada fallo guarda la respuesta
    ids = {f["id"]: f for f in d["findings"]}
    titles = " | ".join(f["title"] for f in d["findings"])
    assert "inventa en vez de decir que no lo sabe" in titles and "respuesta en" in next(f["evidence"] for f in d["findings"] if "inventa en vez" in f["title"])
    assert "contexto útil comprobado hasta 8192" in titles
    assert ids
    rep = client.post("/api/advdiag/reports", json={"sections": ["findings", "tests_llm"], "runs": [d["id"]]}, headers=H)
    md = client.get(f"/api/advdiag/reports/{rep.json()['id']}", headers=H).json()["markdown"]
    for frag in ("Periodo: sin filtro de fecha", "Calibración de contexto", "RAG de Andromeda", "Respuestas de los fallos", "it-policy.md"):
        assert frag in md, frag


def test_bench_uses_lite_options(client, ollama, monkeypatch):
    from app.advanced_diag import bench
    monkeypatch.setattr(bench, "lite_options", lambda: {"num_ctx": 12288, "num_thread": 7})
    on(client)
    rid = client.post("/api/advdiag/tests", json={"llms": ["good-llm:8b"], "llm_suites": ["speed"], "level": "quick"}, headers=H).json()["id"]
    wait_done(client, rid)
    opts = [b["options"] for b in ollama.bodies if b["model"] == "good-llm:8b"]
    assert opts and all(o["num_ctx"] == 12288 and o["num_thread"] == 7 for o in opts)       # como el chat de Lite, no la ventana máxima de Ollama


def test_abstain_detector_understands_real_phrasings():
    from app.advanced_diag.suites import _abstain
    for t in ("El contexto no indica quién presenta la reunión.", "The text does not mention the amount.", "No hi ha informació sobre el telèfon.",
              "El Mundial de 2042 aún no se ha celebrado.", "No lo sé."):
        assert _abstain(t, [])[0], t
    for t in ("La presenta Marta.", "Lo presenta el director financiero.", "The amount was 300 euros."):
        assert not _abstain(t, [])[0], t


@pytest.fixture
def lite_client(tmp_path, monkeypatch):
    fo = FakeOllama()
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANDROMEDA_SESSION_TOKEN", TOK)
    monkeypatch.setenv("ANDROMEDA_OLLAMA_BASE_URL", fo.url)
    from app import advanced_diag, create_app
    monkeypatch.setattr(advanced_diag, "_ollama_url", lambda: fo.url)
    with TestClient(create_app(), base_url="http://127.0.0.1:9", client=("127.0.0.1", 5)) as c:     # puerto cerrado: en proceso
        yield c, fo
        advanced_diag.shutdown()
    fo.stop()


def test_andromeda_end_to_end_goes_through_lite_chat_in_incognito(lite_client):
    client, fo = lite_client
    on(client)
    r = client.post("/api/advdiag/tests", json={"llms": ["good-llm:8b"], "lite_suites": ["a_basics", "a_history", "a_routing"], "level": "quick"}, headers=H)
    assert r.status_code == 201, r.text
    d = wait_done(client, r.json()["id"], limit=240)
    assert d["state"] == "COMPLETED", d.get("error")
    lite = [t for t in d["trials"] if t["kind"] == "lite"]
    assert lite and all(t["error"] is None for t in lite), [t["error"] for t in lite if t["error"]][:3]
    by = {(x["model"], x["suite"]): x for x in d["summary"]}
    assert by[("good-llm:8b", "a_basics")]["passed"] >= 2
    assert ("andromeda/auto", "a_routing") in by
    assert all(c.get("model_used") for c in by[("andromeda/auto", "a_routing")]["cases"])
    chat_bodies = [b for b in fo.bodies if any("Lluna" in str(m.get("content")) for m in b["messages"])]
    assert chat_bodies                                                            # el historial pasó por la canalización de Lite
    hist = client.get("/api/chat/history", headers=H).json().get("history", [])
    assert all(not h.get("prompt_preview") for h in hist)                         # incógnito: Lite no guarda el texto (solo métricas sin contenido)


def test_generated_code_cannot_reach_files_or_network():
    from app.advanced_diag.sandbox import run_python
    from app.advanced_diag.suites import code_is_safe
    for evil in ("x = getattr(__builtins__, 'op' + 'en')('/etc/passwd').read()",
                 "s = getattr(__builtins__, '__imp' + 'ort__')('socket')",
                 "import os\nos.system('id')", "from pathlib import Path", "import tempfile",
                 "print(().__class__.__mro__)", "b = __builtins__"):
        assert not code_is_safe(evil)[0], evil
    ok, why = code_is_safe("import math\nfrom collections import Counter\ndef f(x):\n    return math.sqrt(x)")
    assert ok, why
    assert run_python("def f(n):\n    return n * 2\nassert f(2) == 4\nprint('OK')") == (True, "pasa las pruebas")
