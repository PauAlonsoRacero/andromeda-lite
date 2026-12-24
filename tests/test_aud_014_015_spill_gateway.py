"""AUD-014 (spill: `.andromeda` enlace → nada fuera del workspace; absorbido por V2-SEC-02) y AUD-015 (colisiones de nombres MCP
independientes del orden)."""
import itertools
import os

import pytest

from app.mcp import gateway
from app.mcp.protocol import MCPTool

symlinks = pytest.mark.skipif(not hasattr(os, "symlink") or os.name == "nt", reason="symlinks POSIX")


@symlinks
def test_spill_con_andromeda_symlink_no_escribe_fuera(tmp_path, monkeypatch):
    from app.mcp import spill
    ws, fuera = tmp_path / "ws", tmp_path / "fuera"
    ws.mkdir()
    fuera.mkdir()
    os.symlink(fuera, ws / ".andromeda")
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(ws))
    texto, rel = spill.maybe_spill("x" * 5000, "t", 100)
    assert rel is None and list(fuera.iterdir()) == []
    assert "recortado" in texto


def _t(server, name):
    return MCPTool(name=name, server_id=server, description="d", input_schema={"type": "object"})


@pytest.mark.parametrize("orden", list(itertools.permutations(range(3))))
def test_colision_de_alias_calificado_no_depende_del_orden(orden):
    base = [_t("a__b", "c"), _t("a", "b__c"), _t("s", "x")]
    out, mapa = gateway.expose([base[i] for i in orden])
    # «a__b__c» lo reclaman dos destinos distintos: no se ofrece ninguno ni resuelve a ninguno
    assert "a__b__c" not in mapa
    assert not any(t.name.startswith("a__b__c") for t in out)
    assert mapa.get("x") == ("s", "x") and mapa.get("s__x") == ("s", "x")


def test_externa_no_eclipsa_nativa_ni_su_alias():
    nativa = MCPTool(server_id="builtin-fs", name="s__x", description="n", input_schema={"type": "object"})
    out, mapa = gateway.expose([_t("s", "x"), nativa])
    assert mapa["s__x"] == ("builtin-fs", "s__x")
    assert [t.name for t in out if t.server_id == "s"] == ["x"]
