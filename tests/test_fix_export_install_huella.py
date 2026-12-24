# ruff: noqa: F811
"""FIX-EXPORT: instalar/desinstalar/revertir invalida la huella del catálogo de plugins (antes tardaba hasta SIG_TTL_S = 2 s en reflejarse)."""
from app import plugins as pl
from app.core import install_tx as tx
from tests.test_ad4_in_install import H, comp, ctx, plan  # noqa: F401


def _spy(monkeypatch):
    calls = []
    monkeypatch.setattr(pl, "invalidar_huella", lambda: calls.append(1))
    return calls


def _install(ctx):
    p = plan(ctx, [comp("s1", {"SKILL.md": "# ok\n"})])
    tx.approve(p["id"], p["fingerprint"], H, dangerous=p["approvals_required"]["dangerous_tools"], nonce=p["nonce"], state_dir=ctx["sd"])
    return p


def test_apply_invalida_la_huella(ctx, monkeypatch):
    p = _install(ctx)
    calls = _spy(monkeypatch)
    r = tx.apply(p["id"], state_dir=ctx["sd"])
    assert r["ok"] and calls


def test_uninstall_real_invalida_y_dry_run_no(ctx, monkeypatch):
    p = _install(ctx)
    iid = tx.apply(p["id"], state_dir=ctx["sd"])["install_id"]
    calls = _spy(monkeypatch)
    tx.uninstall(iid, dry_run=True, state_dir=ctx["sd"])
    assert not calls
    tx.uninstall(iid, dry_run=False, state_dir=ctx["sd"])
    assert calls


def test_rollback_invalida_la_huella(ctx, monkeypatch):
    p = _install(ctx)
    tx.apply(p["id"], state_dir=ctx["sd"])
    calls = _spy(monkeypatch)
    r = tx.rollback(p["id"], state_dir=ctx["sd"])
    assert r["ok"] and calls


def test_si_invalidar_falla_la_instalacion_no(ctx, monkeypatch):
    p = _install(ctx)
    monkeypatch.setattr(pl, "invalidar_huella", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    assert tx.apply(p["id"], state_dir=ctx["sd"])["ok"]
