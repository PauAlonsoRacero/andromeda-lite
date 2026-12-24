"""Auditoría 3-dic (seguridad backend): ReDoS, codemode fail-closed, config ejecutable, bajas."""
import asyncio
import importlib
import time
from pathlib import Path

import pytest

from app.agent import codemode as cm
from app.agent.documents import DocumentSet
from app.agent.regex_guard import check_pattern


def _ds():
    ds = DocumentSet.__new__(DocumentSet)
    ds.docs = {"a.txt": {"pages": [{"text": "a" * 40 + "!"}]}}
    return ds


def test_redos_rechazado_rapido():
    t = time.monotonic()
    with pytest.raises(Exception):
        _ds().grep("(a+)+$")
    assert time.monotonic() - t < 0.5


@pytest.mark.parametrize("p", ["(a+)+$", "(a*)*", r"(\w+\s?)*$", "(a|a)*b", "x" * 300])
def test_patrones_peligrosos(p):
    assert check_pattern(p)


@pytest.mark.parametrize("p", ["foo.*bar", "(foo|bar)+", r"\d{3}-\d+", "[a-z]+@x"])
def test_patrones_legitimos(p):
    assert check_pattern(p) is None


def test_codemode_sin_sandbox_bloquea(monkeypatch):
    from app.agent import sandbox
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "auto")
    monkeypatch.setattr(sandbox, "detect", lambda: sandbox.SandboxInfo("none", False, "unrestricted", False, "unrestricted", "x"))
    r = asyncio.run(cm.run("print(1)", [], None, use_os_sandbox=False))
    assert not r.ok and r.calls == 0 and r.error
    r = asyncio.run(cm.run("print(1)", [], None, use_os_sandbox=True))
    assert not r.ok and r.error


def test_codemode_wrap_error_no_se_traga(monkeypatch):
    from app.agent import sandbox
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "auto")
    monkeypatch.setattr(sandbox, "detect", lambda: sandbox.SandboxInfo("bwrap", True, "project", True, "minimal", "x"))
    monkeypatch.setattr(sandbox, "blocked_by_policy", lambda info=None: None)
    def boom(*a, **k):
        raise RuntimeError("fallo")
    monkeypatch.setattr(sandbox, "wrap_argv", boom)
    r = asyncio.run(cm.run("print(1)", [], None))
    assert not r.ok and "aislamiento" in r.error


def test_codemode_off_explicito_ejecuta(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "off")
    r = asyncio.run(cm.run("print(7)", [], None, use_os_sandbox=False))
    assert r.ok and "7" in r.output


def test_exec_config():
    from app.security.exec_config import toca_config_ejecutable as t
    for p in (".vscode/tasks.json", ".envrc", "sub/conftest.py", "Makefile", "package.json", ".github/workflows/x.yml",
              ".husky/pre-commit", ".pre-commit-config.yaml", "pyproject.toml", "setup.py", "tox.ini", "noxfile.py",
              "Dockerfile", "docker-compose.dev.yml", ".gitlab-ci.yml", ".GitHub/Workflows/ci.yml"):
        assert t([p]), p
    for p in ("notas.md", "src/app.py", "README.md"):
        assert t([p]) is None, p


@pytest.mark.parametrize("mode", ["ask", "accept_edits"])
@pytest.mark.parametrize("path", [".vscode/tasks.json", ".envrc", "conftest.py", "Makefile", "package.json",
                                  ".github/workflows/x.yml", ".husky/pre-commit", "pyproject.toml"])
def test_permisos_config_ejecutable(tmp_path, mode, path):
    from app.agent.permissions import PermissionEngine
    from app.agent.tools import default_registry
    from app.core.workspace import Workspace
    root = tmp_path / "ws"
    root.mkdir()
    ws = Workspace(root=root.resolve())
    e = PermissionEngine(default_registry(), ws, mode=mode)
    assert e.decide("write_file", {"path": path, "content": "x"}).action == "ask"
    if mode == "ask":
        assert e.decide("write_file", {"path": "notas.md", "content": "x"}).action == "allow"


def test_protected_reason_mayusculas(tmp_path):
    from app.core.egress_bridge import EgressBridge
    b = EgressBridge(tmp_path / "d")
    assert b.protected_reason(tmp_path / "w" / ".Andromeda" / "policy.yaml")
    assert b.protected_reason(tmp_path / "w" / "POLICIES.json")


def test_public_nat64_y_compat():
    from app.core.egress_proxy import _public
    assert not _public("64:ff9b::7f00:1") and not _public("::127.0.0.1") and not _public("::ffff:127.0.0.1")
    assert _public("8.8.8.8")


def test_launchable_superconjunto():
    from app.routes import files, save_file
    assert (files.OPEN_BLOCKED_EXTS - save_file._CODIGO_QUE_SE_GUARDA) <= save_file._launchable()
    assert save_file._neutralizar_extension("a.desktop") == ("a.desktop.txt", True)
    assert save_file._neutralizar_extension("a.md") == ("a.md", False)


def test_scrub_messages_no_str():
    from app.core import credentials as c
    c.remember_live("supersecreto-123")
    m = [{"role": "user", "content": [{"type": "text", "text": "x supersecreto-123"}, {"type": "image", "data": 1}]},
         {"role": "assistant", "content": None}]
    out = c.scrub_messages(m)
    assert "supersecreto" not in str(out) and out[0]["content"][1] == {"type": "image", "data": 1}
    assert m[0]["content"][0]["text"].endswith("supersecreto-123")


def test_cloud_url_https(monkeypatch):
    from app.cloud import client
    for url, ok in (("http://evil.example", False), ("https://x.example/", True), ("http://127.0.0.1:9000", True)):
        monkeypatch.setenv("ANDROMEDA_CLOUD_URL", url)
        got = client._cloud_url()
        assert (got == url.rstrip("/")) == ok
