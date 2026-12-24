"""AME-029: garantías separadas por eje; una tarea que exige red bloqueada no acepta mecanismos parciales (unshare/jobobject)."""
import pytest

from app.agent import sandbox
from app.core import isolation as iso

EJES = ("fs_read", "fs_write", "network", "ipc", "processes", "resources")


def test_contrato_expone_ejes_separados():
    for k in ("bwrap", "seatbelt", "appcontainer", "unshare", "jobobject", "none", "off", "wsl", "container", None):
        assert set(EJES) <= set(iso.contract(k)), k


def test_parciales_no_son_equivalentes_para_red_estricta():
    assert iso.require(iso.contract("bwrap"), {"net_strict"}) is None
    assert iso.require(iso.contract("seatbelt"), {"net_strict"}) is None
    assert iso.require(iso.contract("appcontainer"), {"net_strict"}) is None
    for k in ("unshare", "jobobject", "none", "off", "wsl", None):
        m = iso.require(iso.contract(k), {"net_strict"})
        assert m and "red bloqueada" in m, k
    assert iso.contract("unshare")["partial"] and iso.contract("jobobject")["partial"] and not iso.contract("bwrap")["partial"]


def test_unshare_no_da_lectura_ni_ipc_aislados():
    assert "lectura confinada" in iso.require(iso.contract("unshare"), {"fs_read_confined"})
    assert "IPC" in iso.require(iso.contract("unshare"), {"ipc_isolated"})
    assert iso.require(iso.contract("bwrap"), {"fs_read_confined", "ipc_isolated", "proc_isolated", "fs_confined", "net_blocked"}) is None


def _info(kind, available=True, net=True):
    return sandbox.SandboxInfo(kind, available, "project", net, "minimal", "x")


@pytest.mark.parametrize("kind", ["unshare", "jobobject", "none", "off"])
def test_sandbox_rechaza_mecanismo_parcial_o_ausente(kind):
    info = _info(kind, available=kind in ("unshare", "jobobject"), net=kind == "unshare")
    assert sandbox.require_guarantees({"net_strict"}, info)
    g = sandbox.guarantees(info)
    assert set(EJES) - {"fs_read", "fs_write"} <= set(g) and g["partial"] is True


def test_bwrap_cumple_y_guarantees_lo_refleja():
    info = _info("bwrap")
    assert sandbox.require_guarantees({"net_strict", "fs_confined"}, info) is None
    g = sandbox.guarantees(info)
    assert g["network"] == "bloqueada" and g["ipc"] == "aislado" and g["partial"] is False


def test_politica_auto_sigue_fallando_cerrado_sin_aislamiento(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_SANDBOX_ALLOW_PARTIAL", raising=False)
    monkeypatch.setenv("ANDROMEDA_SANDBOX", "auto")
    assert sandbox.blocked_by_policy(_info("none", available=False))
    assert sandbox.blocked_by_policy(_info("unshare", net=True))
    assert sandbox.blocked_by_policy(_info("jobobject", net=False))
