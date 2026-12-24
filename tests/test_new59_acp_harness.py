"""NEW-59 — ACP sobre el harness: un editor inicia sesión, el prompt va al agente (/api/agent/jobs) con su política; las
aprobaciones del harness se preguntan al editor y una acción denegada no se ejecuta; /apply y /run consultan la política
(/api/agent/acp/check) antes de pedir permiso al editor. Backend simulado en el lado CLI; ruta real con TestClient."""
import io
import json
import os
import threading
import time

import cli.andromeda_cli as cli


PROJ = os.path.abspath("/proj")


def _lineas(out):
    return [json.loads(x) for x in out.getvalue().splitlines() if x.strip()]


class Backend:
    """Simula /api/agent/jobs: emite una aprobación y solo «ejecuta» la herramienta si se aprueba."""

    def __init__(self, check="allow"):
        self.posts, self.check, self.ran, self.approved = [], check, [], threading.Event()
        self.allow = None

    def post(self, url, data, timeout=0):
        self.posts.append((url, data))
        if url.endswith("/api/agent/jobs"):
            return {"job_id": "j1"}
        if url.endswith("/approve"):
            self.allow = data["allow"]
            if data["allow"]:
                self.ran.append("write_file")
            self.approved.set()
            return {"ok": True}
        if url.endswith("/api/agent/acp/check"):
            return {"action": self.check, "reason": "política del proyecto" if self.check == "deny" else ""}
        if url.endswith("/api/agent/assess"):
            return {"blocked": [], "warnings": []}
        return {}

    def get(self, url, timeout=0):
        if "/api/code/folders" in url:
            return {"folders": [{"id": "f1", "path": PROJ}]}
        if "/api/models/ollama" in url:
            return {"models": ["m1"]}
        if not self.approved.is_set():
            return {"status": "waiting_approval", "next": 1,
                    "events": [{"type": "approval", "id": "ap1", "name": "write_file", "preview": "a.txt", "reason": "escribe"}]}
        txt = "hecho" if self.allow else "no se escribió"
        return {"status": "done", "next": 2, "events": [{"type": "assistant", "text": txt}], "result": {"text": txt}}


def _agente(be, opcion):
    out = io.StringIO()
    ag = cli.AcpAgent("http://b", out=out, stream=lambda *a: None, post=be.post, get=be.get, harness=True, poll=0.01)
    ag.handle({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {}}})
    ag.handle({"jsonrpc": "2.0", "id": 1, "method": "session/new", "params": {"cwd": PROJ, "mcpServers": []}})
    sid = _lineas(out)[1]["result"]["sessionId"]
    ag.handle({"jsonrpc": "2.0", "id": 2, "method": "session/prompt", "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "crea a.txt"}]}})
    for _ in range(300):                                          # el editor contesta la petición de permiso
        req = next((m for m in _lineas(out) if m.get("method") == "session/request_permission"), None)
        if req:
            ag.handle({"jsonrpc": "2.0", "id": req["id"], "result": {"outcome": {"outcome": "selected", "optionId": opcion}}})
            break
        time.sleep(0.01)
    for t in ag.threads:
        t.join(5)
    return _lineas(out), be


def test_sesion_en_el_harness_y_permitir():
    ms, be = _agente(Backend(), "allow")
    job = next(d for u, d in be.posts if u.endswith("/api/agent/jobs"))
    assert job["permission_mode"] == "ask" and job["folder_id"] == "f1" and job["mode"] == "act"
    assert job["messages"][-1] == {"role": "user", "content": "crea a.txt"}
    assert be.ran == ["write_file"]
    assert next(m for m in ms if m.get("id") == 2)["result"]["stopReason"] == "end_turn"
    assert any(m.get("params", {}).get("update", {}).get("content", {}).get("text") == "hecho" for m in ms)


def test_accion_denegada_no_se_ejecuta():
    ms, be = _agente(Backend(), "reject")
    assert be.allow is False and be.ran == []


def test_apply_y_run_pasan_por_la_politica():
    be = Backend(check="deny")
    out = io.StringIO()
    ag = cli.AcpAgent("http://b", out=out, stream=lambda *a: None, post=be.post, get=be.get, harness=True)
    ag.client_caps = {"fs": {"readTextFile": False, "writeTextFile": True}, "terminal": True}
    ses = {"history": [{"role": "assistant", "content": "```py\nprint(1)\n```"}], "cancel": threading.Event(), "busy": False,
           "cwd": PROJ, "folder_id": "f1"}
    assert "política" in ag._command("s", ses, "/apply a.py")
    assert "política" in ag._command("s", ses, "/run ls")
    assert not any(m.get("method") == "session/request_permission" for m in _lineas(out))     # denegado: ni se pregunta
    checks = [d for u, d in be.posts if u.endswith("/api/agent/acp/check")]
    assert [c["tool"] for c in checks] == ["write_file", "run_command"] and all(c["folder_id"] == "f1" for c in checks)


def test_ruta_check_http(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    with TestClient(create_app()) as c:
        r = c.post("/api/agent/acp/check", json={"tool": "write_file", "args": {"path": "/etc/passwd"}}).json()
        assert r["action"] == "deny"
        r = c.post("/api/agent/acp/check", json={"tool": "write_file", "args": {"path": "nota.txt"}}).json()
        assert r["action"] in ("ask", "allow")
        assert c.post("/api/agent/acp/check", json={"tool": "delete", "args": {}}).json()["error_key"] == "err.invalid_request"
        assert c.post("/api/agent/acp/check", json={"tool": "write_file", "args": {}, "folder_id": "nope"}).status_code == 400
