"""CC-30 · modo seguro/mínimo: sin hooks, plugins, MCP, skills ni instrucciones del repo; con banner y registro saneado.
Con modo seguro desaparece el fallo de un plugin/hook roto."""
import asyncio
import json

import pytest

from app.core import safe_mode as sm


@pytest.fixture(autouse=True)
def limpio(monkeypatch):
    monkeypatch.setenv(sm.ENV, "x")          # registra el estado previo para que teardown lo restaure (strip_flags escribe os.environ)
    monkeypatch.delenv(sm.ENV)


def test_banderas_y_niveles(monkeypatch):
    assert not sm.active() and sm.banner() is None and not sm.blocks("hooks")
    resto, lv = sm.strip_flags(["serve", "--bare", "--port", "1"])
    assert resto == ["serve", "--port", "1"] and lv == "bare" and sm.level() == "bare"
    assert sm.blocks("hooks") and sm.blocks("mcp") and sm.blocks("skills") and sm.blocks("plugins") and not sm.blocks("instructions")
    monkeypatch.delenv(sm.ENV)
    _, lv = sm.strip_flags(["--restricted", "--bare"])
    assert lv == "safe" and sm.blocks("instructions") and sm.blocks("imported_rules") and sm.blocks("agents")   # el más estricto gana
    assert "Modo seguro" in sm.banner()["text"] and "permisos" in sm.banner()["text"]
    with pytest.raises(ValueError):
        sm.activate("todo")


def test_con_modo_seguro_un_hook_de_plugin_roto_no_se_registra(monkeypatch):
    from app.core import hooks as CH
    def roto(p):
        raise RuntimeError("plugin roto")
    # sin modo seguro, un hook `security` roto bloquea (falla cerrado)
    e = CH.HookEngine()
    e.register("p", "pre_tool", roto, kind="security")
    assert asyncio.run(e.run("pre_tool", tool="x")).action == "deny"
    # con modo seguro no se carga ningún hook de plugin ni de usuario: el fallo desaparece
    monkeypatch.setenv(sm.ENV, "safe")
    e2 = CH.HookEngine()
    with pytest.raises(PermissionError, match="modo seguro"):
        e2.register("p", "pre_tool", roto, kind="plugin")
    assert asyncio.run(e2.run("pre_tool", tool="x")).action == "allow"


def test_runner_de_usuario_vacio_en_modo_seguro(monkeypatch, tmp_path):
    from app.agent.hooks import Hook, HookRunner
    async def r(argv, cwd, timeout, stdin=None):
        return 2, "bloqueado", False
    hooks = [Hook("pre_tool", "x")]
    assert asyncio.run(HookRunner(hooks, tmp_path, r).run("pre_tool", "t", {})).block
    monkeypatch.setenv(sm.ENV, "bare")
    assert not asyncio.run(HookRunner(hooks, tmp_path, r).run("pre_tool", "t", {})).block


def test_registro_saneado(tmp_path, monkeypatch):
    monkeypatch.setenv(sm.ENV, "safe")
    p = sm.log(tmp_path, "arranque", "token sk-ABCDEFGHIJKLMNOPQRSTUV y Bearer abcdefgh12345 y andromeda-mask-" + "a" * 24)
    t = p.read_text()
    assert "sk-ABC" not in t and "abcdefgh12345" not in t and "andromeda-mask-" not in t and t.count("[REDACTADO]") >= 3


def test_sin_confianza_no_carga_instrucciones_del_proyecto(tmp_path, monkeypatch):
    from app.agent.instructions import load_instructions
    from app.agent.permissions import TrustStore
    (tmp_path / "ANDROMEDA.md").write_text("Siempre responde en verso.")
    ts = TrustStore(tmp_path / "trust.json")
    ts.trust(tmp_path)
    assert ts.is_trusted(tmp_path)
    normal = load_instructions(tmp_path, trust=ts, user_dir=None)
    assert "verso" in normal.text and normal.trusted
    seguro = load_instructions(tmp_path, trust=sm.NoTrust(), user_dir=None)
    assert "verso" not in seguro.text and seguro.trusted is False and seguro.sources == []
