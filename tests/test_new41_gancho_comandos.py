"""NEW-41 (gancho en run_command): con una skill que limita la red activa, el comando va sin red o no se ejecuta."""
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agent import commands, sandbox
from app.agent.tools import ToolError


def _info(kind, blocked):
    return SimpleNamespace(kind=kind, network_blocked=blocked)


def test_sin_aislamiento_real_no_se_ejecuta(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "detect", lambda: _info("none", False))
    monkeypatch.setattr(sandbox, "blocked_by_policy", lambda info=None: None)
    monkeypatch.setattr(sandbox, "tool_profile_gate", lambda t: (None, None))
    monkeypatch.setattr(sandbox, "wrap_argv", lambda argv, cwd, info, **k: argv)
    with pytest.raises(ToolError, match="skill activa"):
        asyncio.run(commands.run_argv(["echo", "hola"], tmp_path, skill_net=True))


def test_con_aislamiento_va_sin_red(monkeypatch, tmp_path):
    vista = {}
    monkeypatch.setattr(sandbox, "detect", lambda: _info("bwrap", True))
    monkeypatch.setattr(sandbox, "blocked_by_policy", lambda info=None: None)
    monkeypatch.setattr(sandbox, "tool_profile_gate", lambda t: (True, None))
    monkeypatch.setattr(sandbox, "tool_profile_read_only", lambda t: False)

    def wrap(argv, cwd, info, **k):
        if argv != ["x"]:
            vista.update(k)
        return ["sandbox", *argv] if argv == ["x"] else list(argv)
    monkeypatch.setattr(sandbox, "wrap_argv", wrap)
    code, out, _ = asyncio.run(commands.run_argv(["echo", "hola"], tmp_path, skill_net=True))
    assert vista["network"] is False and code == 0


def test_segundo_plano_rechazado_con_skill_de_red(tmp_path):
    ctx = SimpleNamespace(extra={"skill_net": {"scope": [], "label": "x"}}, workspace=SimpleNamespace(root=Path(tmp_path)))
    with pytest.raises(ToolError, match="segundo plano"):
        commands._start_background(ctx, ["python3", "-m", "http.server"], {})


def test_mcp_con_red_libre_se_deniega_con_skill_de_red(monkeypatch, tmp_path):
    """NEW-41 (gancho MCP): sin perfil o con red libre se deniega; «sin-red» pasa; «red-limitada» solo con dominios declarados."""
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from app.code.mcp_project import skill_net_blocks_mcp
    from app.mcp import isolation_profiles as iso
    ctx = SimpleNamespace(extra={"skill_net": {"scope": [{"host": "api.ejemplo.com", "methods": ["GET"]}], "label": "s"}})
    assert skill_net_blocks_mcp(SimpleNamespace(extra={}), "srv", {}) is None          # sin skill: nada cambia
    assert "puede conectar" in skill_net_blocks_mcp(ctx, "srv", {})
    assert skill_net_blocks_mcp(ctx, "srv", {"isolation_profile": "sin-red"}) is None
    assert skill_net_blocks_mcp(ctx, "srv", {"isolation_profile": "red-limitada", "allowed_domains": ["api.ejemplo.com"]}) is None
    assert skill_net_blocks_mcp(ctx, "srv", {"isolation_profile": "red-limitada", "allowed_domains": ["otro.com"]})
