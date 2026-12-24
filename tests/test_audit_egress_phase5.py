"""Fase 5.4: auditoría encadenada hash+HMAC, lista de salida con rechazo de IP privadas/metadatos y silencio de red."""
import json
import socket
import stat

import pytest

from app.core.netpolicy import NetPolicy, OfflineError
from app.observability.audit_chain import AuditChain


def test_chain_verifies_and_key_is_private(tmp_path):
    a = AuditChain(tmp_path)
    for i in range(5):
        a.append({"tool": "write_file", "target": f"f{i}", "ok": True})
    assert a.verify() == {"ok": True, "records": 5}
    assert stat.S_IMODE((tmp_path / "audit.key").stat().st_mode) == 0o600


def _lines(a):
    return a.path.read_text().splitlines()


def test_modified_record_detected(tmp_path):
    a = AuditChain(tmp_path)
    for i in range(4):
        a.append({"i": i})
    ls = _lines(a)
    r = json.loads(ls[1])
    r["event"]["i"] = 99
    ls[1] = json.dumps(r)
    a.path.write_text("\n".join(ls) + "\n")
    v = a.verify()
    assert not v["ok"] and v["broken_at"] == 2 and "modificado" in v["reason"]


def test_deleted_record_detected(tmp_path):
    a = AuditChain(tmp_path)
    for i in range(4):
        a.append({"i": i})
    ls = _lines(a)
    del ls[1]
    a.path.write_text("\n".join(ls) + "\n")
    v = a.verify()
    assert not v["ok"] and v["broken_at"] == 2


def test_reordered_records_detected(tmp_path):
    a = AuditChain(tmp_path)
    for i in range(3):
        a.append({"i": i})
    ls = _lines(a)
    ls[1], ls[2] = ls[2], ls[1]
    a.path.write_text("\n".join(ls) + "\n")
    assert not a.verify()["ok"]


def test_rehashed_record_without_key_detected_by_hmac(tmp_path):
    a = AuditChain(tmp_path)
    a.append({"i": 0})
    a.append({"i": 1})
    ls = _lines(a)
    r = json.loads(ls[1])
    r["event"] = {"i": 777}
    r["hash"] = AuditChain._digest(r["n"], r["ts"], r["event"], r["prev"])      # el atacante recalcula el hash pero no tiene la clave
    ls[1] = json.dumps(r)
    a.path.write_text("\n".join(ls) + "\n")
    v = a.verify()
    assert not v["ok"] and "HMAC" in v["reason"]


def test_truncated_tail_is_not_silent_but_prefix_is_valid(tmp_path):
    a = AuditChain(tmp_path)
    for i in range(3):
        a.append({"i": i})
    ls = _lines(a)[:2]
    a.path.write_text("\n".join(ls) + "\n")
    assert a.verify() == {"ok": True, "records": 2}                              # límite conocido: el recorte de COLA no se detecta sin ancla externa


def test_append_after_reopen_continues_chain(tmp_path):
    AuditChain(tmp_path).append({"i": 0})
    b = AuditChain(tmp_path)
    b.append({"i": 1})
    assert b.verify() == {"ok": True, "records": 2}


def test_garbage_line_detected(tmp_path):
    a = AuditChain(tmp_path)
    a.append({"i": 0})
    with a.path.open("a") as f:
        f.write("no es json\n")
    assert not a.verify()["ok"]


# ── lista de salida ───────────────────────────────────────────────────────────
def test_allowlist_blocks_other_hosts_and_allows_subdomains():
    p = NetPolicy()
    p.set_allowlist(["duckduckgo.com", "wikipedia.org"])
    p.guard("b", "https://duckduckgo.com/html")
    p.guard("b", "https://es.wikipedia.org/w")
    with pytest.raises(OfflineError):
        p.guard("b", "https://evil.example/x")
    with pytest.raises(OfflineError):
        p.guard("b", "https://notwikipedia.org/x")                               # sufijo que no es subdominio
    assert p.log(1)[0]["allowed"] is False


@pytest.mark.parametrize("url", ["http://169.254.169.254/latest/meta-data", "http://127.0.0.1:8080/", "http://10.0.0.5/", "http://[::1]/",
                                 "http://192.168.1.1/", "http://[::ffff:10.0.0.1]/"])
def test_strict_mode_rejects_private_and_metadata(url):
    p = NetPolicy()
    p.set_block_private(True)
    with pytest.raises(OfflineError):
        p.guard("x", url)


def test_default_does_not_block_local_uses():
    p = NetPolicy()
    p.guard("x", "http://127.0.0.1:11434/api")                                   # Ollama local sigue funcionando por defecto


def test_public_ip_allowed_in_strict_mode():
    p = NetPolicy()
    p.set_block_private(True)
    p.guard("x", "https://93.184.216.34/")


# ── silencio de red ───────────────────────────────────────────────────────────
def test_network_silence_on_startup_and_basic_requests(tmp_path, monkeypatch):
    """Arrancar la app y hacer peticiones locales NO abre ninguna conexión a hosts no locales."""
    from fastapi.testclient import TestClient

    from app import create_app
    attempts = []
    real = socket.socket.connect

    def spy(self, addr, *a, **k):
        host = addr[0] if isinstance(addr, tuple) else str(addr)
        if host not in ("127.0.0.1", "::1", "localhost", "testserver"):
            attempts.append(host)
            raise OSError("red bloqueada por el test")
        return real(self, addr, *a, **k)
    monkeypatch.setattr(socket.socket, "connect", spy)
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:                                            # con arranque real (lifespan)
        for path in ("/api/health", "/api/skills", "/api/policy"):
            c.get(path)
    assert attempts == [], attempts


def test_loop_audits_denials_without_args(tmp_path):
    import asyncio

    from app.agent.loop import AgentLoop, ModelReply
    from app.agent.permissions import PermissionEngine
    from app.agent.policy import ProjectPolicy
    from app.agent.registry import build_registry
    from app.agent.tools import ToolContext
    from app.core.workspace import Workspace
    reg = build_registry()
    ws = Workspace(root=tmp_path)
    eng = PermissionEngine(reg, ws, policy=ProjectPolicy.from_dict({"tools": {"deny": ["write_file"]}}))
    seq = iter([ModelReply(content="", tool_calls=[{"name": "write_file", "arguments": {"path": "a.txt", "content": "SECRETO"}}]),
                ModelReply(content="fin", tool_calls=[])])

    async def chat(msgs, opts):
        return next(seq)
    ctx = ToolContext(workspace=ws, extra={"data_dir": tmp_path})
    loop = AgentLoop(reg, chat, ctx, engine=eng)
    asyncio.run(loop.run([{"role": "user", "content": "x"}]))
    chain = AuditChain(tmp_path)
    assert chain.verify()["records"] >= 1
    txt = chain.path.read_text()
    assert "write_file" in txt and "SECRETO" not in txt and not (tmp_path / "a.txt").exists()
