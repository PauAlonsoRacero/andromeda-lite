"""web_search del agente: pide permiso la primera vez (con destino visible), guarda el consentimiento y devuelve resultados citables."""
import asyncio

from app.agent.permissions import PermissionEngine
from app.agent.registry import build_registry
from app.core import search_settings as ss
from app.core.workspace import Workspace


async def _fake(q, n=5):
    return [{"title": "Bitcoin hoy", "url": "https://ejemplo.org/btc", "snippet": "BTC cotiza a 70.000"}]


def _engine(tmp_path):
    return PermissionEngine(build_registry(), Workspace(tmp_path))


def test_sin_consentimiento_pregunta_con_destino(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.delenv("ANDROMEDA_SEARCH_CONSENT_ASSUME", raising=False)
    d = _engine(tmp_path).decide("web_search", {"query": "x"})
    assert d.action == "ask" and "saldrá a" in d.reason


def test_con_consentimiento_se_permite(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    ss.give_consent(["wikipedia"])
    assert _engine(tmp_path).decide("web_search", {"query": "x"}).action == "allow"


def test_herramienta_devuelve_resultados_con_url(tmp_path):
    from app.agent.web import make_search_tool
    from app.agent.tools import ToolContext
    t = make_search_tool(_fake)
    ctx = ToolContext(workspace=Workspace(tmp_path), extra={})
    out = t.handler(ctx, {"query": "bitcoin"})
    assert "https://ejemplo.org/btc" in out and "70.000" in out


def test_incognito_no_busca(tmp_path):
    import pytest
    from app.agent.tools import ToolContext, ToolError
    from app.agent.web import make_search_tool
    with pytest.raises(ToolError):
        make_search_tool(_fake).handler(ToolContext(workspace=Workspace(tmp_path), extra={"incognito": True}), {"query": "x"})
