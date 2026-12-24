"""CLI 1.3 de punta a punta: proceso real del CLI contra el backend real con Ollama falso (sin GPU)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.e2e import harness

ROOT = Path(__file__).resolve().parent.parent
CLI = str(ROOT / "cli" / "andromeda_cli.py")
TOKEN = "tok-e2e-cli-13"


def _run(args, tmp, port, stdin=None):
    env = {**os.environ, "ANDROMEDA_DATA_DIR": str(tmp / "data"), "HOME": str(tmp), "ANDROMEDA_URL": f"http://127.0.0.1:{port}", "ANDROMEDA_TOKEN": TOKEN}
    return subprocess.run([sys.executable, CLI, *args], input=stdin, capture_output=True, text=True, env=env, timeout=90, cwd=tmp)  # noqa: S603


def test_print_json_y_stream_json_reales(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SESSION_TOKEN", TOKEN)
    with harness.stack(tmp_path, fake_ollama=True) as (port, _ws):
        r = _run(["-p", "hola", "--output-format", "json"], tmp_path, port)
        assert r.returncode == 0, r.stderr
        d = json.loads(r.stdout)
        assert d["type"] == "result" and not d["is_error"] and "informe.md" in d["result"]

        r = _run(["-p", "resume", "--output-format", "stream-json"], tmp_path, port, stdin="texto de entrada")
        assert r.returncode == 0, r.stderr
        ev = [json.loads(x) for x in r.stdout.splitlines()]               # stdout = solo JSON
        assert ev[0]["subtype"] == "init" and ev[-1]["type"] == "result" and not ev[-1]["is_error"]

        r = _run(["doctor", "--json"], tmp_path, port)
        ids = {x["id"]: x["status"] for x in json.loads(r.stdout)}
        assert ids["backend"] == "ok" and ids["ollama"] == "ok"


def test_backend_caido_sale_3(tmp_path):
    r = _run(["-p", "hola", "--output-format", "json", "--no-autostart"], tmp_path, harness.free_port())
    assert r.returncode == 3
    assert json.loads(r.stdout)["exit_code"] == 3


def test_mcp_serve_contra_backend_real(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SESSION_TOKEN", TOKEN)
    with harness.stack(tmp_path, fake_ollama=True) as (port, _ws):
        msgs = ('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"andromeda_status","arguments":{}}}\n'
                '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"andromeda_list_files","arguments":{}}}\n')
        r = _run(["mcp-serve"], tmp_path, port, stdin=msgs)
        a, b = [json.loads(x) for x in r.stdout.splitlines()]
        assert not a["result"]["isError"] and "ollama" in a["result"]["content"][0]["text"]
        assert not b["result"]["isError"], b


def test_acp_contra_backend_real(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SESSION_TOKEN", TOKEN)
    with harness.stack(tmp_path, fake_ollama=True) as (port, _ws):
        msgs = ('{"jsonrpc":"2.0","id":0,"method":"initialize","params":{"protocolVersion":1}}\n'
                '{"jsonrpc":"2.0","id":1,"method":"session/new","params":{"cwd":"/tmp","mcpServers":[]}}\n').replace('"/tmp"', json.dumps(os.path.abspath("/tmp")))
        # el id de sesión es aleatorio: se hace en dos pasos con un proceso que lee de un pipe
        env = {**os.environ, "ANDROMEDA_DATA_DIR": str(tmp_path / "data"), "HOME": str(tmp_path),
               "ANDROMEDA_URL": f"http://127.0.0.1:{port}", "ANDROMEDA_TOKEN": TOKEN}
        p = subprocess.Popen([sys.executable, CLI, "acp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)  # noqa: S603
        p.stdin.write(msgs); p.stdin.flush()
        p.stdout.readline()
        sid = json.loads(p.stdout.readline())["result"]["sessionId"]
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "session/prompt", "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "hola"}]}}) + "\n")
        p.stdin.close()
        salida = [json.loads(x) for x in p.stdout.read().splitlines()]          # todo stdout debe ser JSON válido
        p.wait(timeout=60)
        # ACP: `session/update` lleva varios tipos (available_commands_update, tool_call…); el texto va en agent_message_chunk
        upds = [m["params"]["update"] for m in salida if m.get("method") == "session/update"]
        assert all("sessionUpdate" in u for u in upds), upds
        texto = "".join(u["content"]["text"] for u in upds if u["sessionUpdate"] == "agent_message_chunk")
        assert "informe.md" in texto and salida[-1]["result"] == {"stopReason": "end_turn"}


def test_agent_real_permisos_por_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SESSION_TOKEN", TOKEN)
    with harness.stack(tmp_path, fake_ollama=True) as (port, ws):
        destino = ws / "informe.md"
        destino.write_text("ORIGINAL")
        # sin terminal: sobrescribir exige aprobación y se DENIEGA → el archivo no cambia
        r = _run(["--agent", "-p", "haz el informe", "--output-format", "json", "--model", "fake:1b"], tmp_path, port)
        assert r.returncode == 0, r.stderr
        d = json.loads(r.stdout)
        assert any(x["tool"] == "write_file" for x in d["permission_denials"]) and destino.read_text() == "ORIGINAL"
        # accept-edits: el backend lo permite y el archivo cambia
        r = _run(["--agent", "-p", "haz el informe", "--output-format", "json", "--model", "fake:1b", "--permission-mode", "accept-edits"], tmp_path, port)
        assert r.returncode == 0, r.stderr
        assert json.loads(r.stdout)["permission_denials"] == [] and "Resumen de prueba" in destino.read_text()
        # plan: el backend lo impide aunque el modelo lo pida
        destino.write_text("ORIGINAL")
        r = _run(["--agent", "-p", "haz el informe", "--output-format", "json", "--model", "fake:1b", "--permission-mode", "plan"], tmp_path, port)
        assert destino.read_text() == "ORIGINAL"


def test_import_skills_y_mcp_reales(tmp_path, monkeypatch):
    import urllib.request
    monkeypatch.setenv("ANDROMEDA_SESSION_TOKEN", TOKEN)
    proj = tmp_path / "proj"
    sk = proj / ".claude" / "skills" / "mi-skill"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text("---\nname: mi-skill\ndescription: Resume documentos largos cuando el usuario lo pida\n---\nResume en 5 puntos.\n")
    (proj / ".mcp.json").write_text(json.dumps({"mcpServers": {"git": {"command": "uvx", "args": ["mcp-server-git==2026.10.19"], "env": {"K": "valor-secreto"}}}}))
    with harness.stack(tmp_path, fake_ollama=True) as (port, _ws):
        env = {**os.environ, "ANDROMEDA_DATA_DIR": str(tmp_path / "data"), "HOME": str(tmp_path / "h"), "ANDROMEDA_URL": f"http://127.0.0.1:{port}", "ANDROMEDA_TOKEN": TOKEN}
        r = subprocess.run([sys.executable, CLI, "import", "claude", "--skills", "--mcp", "--force"], capture_output=True, text=True, env=env, cwd=proj, timeout=60)   # noqa: S603
        assert r.returncode == 0, r.stdout + r.stderr

        def get(path):
            q = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"X-Andromeda-Token": TOKEN})
            return json.loads(urllib.request.urlopen(q, timeout=10).read())          # noqa: S310
        assert any(s.get("id") == "mi-skill" for s in (get("/api/skills").get("skills") or get("/api/skills")))
        imp = get("/api/mcp/imported")["servers"]
        assert len(imp) == 1 and imp[0]["approved"] is False and "valor-secreto" not in json.dumps(imp)
        # aprobar con el CLI y comprobar que sigue sin estar activo
        a = subprocess.run([sys.executable, CLI, "mcp", "approve", imp[0]["id"], "--fingerprint", imp[0]["fingerprint"]], capture_output=True, text=True, env=env, timeout=30)   # noqa: S603
        assert a.returncode == 0, a.stdout + a.stderr
        assert get("/api/mcp/imported")["servers"][0]["approved"] is True
        srv = {s["id"]: s for s in get("/api/mcp/servers")["servers"]}[imp[0]["id"]]
        assert srv["enabled"] is False and srv["connected"] is False
