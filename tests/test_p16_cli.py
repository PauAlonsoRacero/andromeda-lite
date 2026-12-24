"""P16: `andromeda run` (mismos permisos que la GUI, códigos 0/1/2/3), `audit verify`, `bench` con Ollama simulado,
`mcp pin/test/add` y comprobaciones nuevas de `doctor`."""
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "cli"))
import andromeda_cli as cli  # noqa: E402


def falso_backend(eventos, status="done", result=None):
    enviados = []

    def get(url, timeout=0):
        if url.endswith("/api/health"):
            return {"status": "ok"}
        if "/api/agent/jobs/" in url:
            return {"status": status, "events": eventos, "next": len(eventos), "result": result or {"text": "hecho"}}
        return {}

    def post(url, body=None, timeout=0):
        enviados.append((url, body))
        return {"job_id": "j1"} if url.endswith("/api/agent/jobs") else {}
    return get, post, enviados


def test_run_ok_y_cuerpo_con_permisos_de_la_gui():
    get, post, env = falso_backend([])
    code = cli.cmd_run(["haz algo", "--model", "m", "--network", "off", "--sandbox", "none"], get=get, post=post,
                       out=io.StringIO(), sleep=lambda s: None)
    body = env[0][1]
    assert code == 0 and body["network"] == "off" and body["sandbox"] == "none" and body["enable_run_command"] is False
    assert body["permission_mode"] in ("ask", "default", "accept_edits", "manual")


def test_run_accion_denegada_da_2():
    get, post, env = falso_backend([{"type": "approval", "id": "a", "name": "write_file"}])
    code = cli.cmd_run(["borra", "--model", "m", "--approval", "never"], get=get, post=post, out=io.StringIO(), sleep=lambda s: None)
    assert code == 2 and any(u.endswith("/approve") and b["allow"] is False for u, b in env)


def test_run_limite_da_3_y_tres_denegaciones_da_2():
    get, post, _ = falso_backend([{"type": "stopped", "reason": "rounds"}])
    assert cli.cmd_run(["x", "--model", "m"], get=get, post=post, out=io.StringIO(), sleep=lambda s: None) == 3
    get, post, _ = falso_backend([{"type": "stopped", "reason": "denials"}])
    assert cli.cmd_run(["x", "--model", "m"], get=get, post=post, out=io.StringIO(), sleep=lambda s: None) == 2


def test_run_error_da_1():
    get, post, _ = falso_backend([], status="error")
    assert cli.cmd_run(["x", "--model", "m"], get=get, post=post, out=io.StringIO(), sleep=lambda s: None) == 1


def test_audit_verify_detecta_manipulacion(tmp_path):
    sys.path.insert(0, str(RAIZ / "backend"))
    from app.core.audit import AuditLog
    log = AuditLog(tmp_path, "mcp_audit.jsonl")
    for i in range(3):
        log.record("s", "t", {"i": i}, 1.0, True, 10)
    assert cli.cmd_audit(["verify"], data_dir=tmp_path) == 0
    lineas = log.path.read_text().splitlines()
    log.path.write_text("\n".join([lineas[0], lineas[2]]) + "\n")
    assert cli.cmd_audit(["verify"], data_dir=tmp_path) == 1


def test_bench_con_ollama_simulado(capsys):
    class R(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    resp = json.dumps({"eval_count": 100, "eval_duration": 2_000_000_000, "prompt_eval_count": 20,
                       "prompt_eval_duration": 100_000_000, "load_duration": 0}).encode()
    assert cli.cmd_bench(["--model", "m", "--runs", "2", "--json"], urlopen=lambda req, timeout=0: R(resp)) == 0
    assert json.loads(capsys.readouterr().out)["tok_s_mediana"] == 50.0
    assert cli.cmd_bench(["--model", "m", "--ollama", "http://192.168.1.5:11434"]) == 2       # solo local


def test_doctor_p16(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "_data_dir", lambda: tmp_path)
    (tmp_path / "mcp_secrets.json").write_text("{}")
    import os
    if os.name == "posix":
        os.chmod(tmp_path / "mcp_secrets.json", 0o644)
    res = []

    def add(i, st, msg, hint=""):
        res.append((i, st))

    def get(url, t=0):
        return {"servers": [{"id": "x", "pin": "unpinned"}]} if "imported" in url else {"models": ["qwen3:8b"]}
    cli._doctor_p16(add, "http://127.0.0.1:8771", get, {"reachable": True},
                    env={"OLLAMA_HOST": "0.0.0.0:11434", "AUTH_REQUIRED": "0"})
    d = dict(res)
    assert d["ollama_host"] == "warn" and d["ollama_env"] == "warn" and d["embeddings"] == "warn"
    assert d["api_bind"] == "ok" and d["auth"] == "warn" and d["mcp_pin"] == "warn"
    if os.name == "posix":
        assert d["mcp_secrets"] == "fail"


def test_mcp_pin_falla_si_hay_sin_fijar(capsys):
    def get(url, t=0):
        return {"servers": [{"id": "a", "pin": "pinned", "command": ["npx", "x@1.0.0"], "fingerprint": "f"},
                            {"id": "b", "pin": "unpinned", "command": ["npx", "y"], "fingerprint": "g"}]}
    assert cli.cmd_mcp(["pin"], get=get) == 1


@pytest.mark.parametrize("sub", ["run", "audit", "plugin", "bench", "skills"])
def test_subcomandos_responden_a_help(sub):
    r = subprocess.run([sys.executable, str(RAIZ / "cli" / "andromeda_cli.py"), sub, "--help"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "usage" in r.stdout.lower()
