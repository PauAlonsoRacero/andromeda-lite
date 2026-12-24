"""AME-014 — pasar de allowlist a «sin declarar» amplía; un id de skill activo desconocido bloquea la red."""
from types import SimpleNamespace

from app.skills import policy


def _sk(i, net=None, origin=""):
    meta = {"andromeda-origin": origin} if origin else {}
    if net is not None:
        meta["andromeda-network"] = net
    return SimpleNamespace(id=i, metadata=meta, allowed_tools=[], description="", plugin="")


class Reg:
    def __init__(self, *sks):
        self.d = {s.id: s for s in sks}

    def get(self, i):
        return self.d.get(i)


def test_de_allowlist_a_sin_declarar_es_ampliacion():
    old = [{"host": "api.ejemplo.test", "methods": ["GET"]}]
    d = policy.network_diff(old, None)
    assert d and d["inherits_global"] is True and d["was"] == ["api.ejemplo.test"]
    assert policy.network_diff([], None)["inherits_global"] is True         # de «none» a heredar también amplía
    assert policy.network_diff(None, None) == {}                            # sin declarar → sin declarar: nada nuevo


def test_update_review_marca_la_ampliacion_de_red():
    from app.skills.importer import update_review
    viejo = _sk("a", "api.ejemplo.test")
    r = update_review(viejo, {"network_effective": None, "invocation": "both"})
    assert "network" in r and r["network"]["inherits_global"] is True


def test_id_desconocido_bloquea_en_lugar_de_heredar_global():
    reg = Reg(_sk("ok"))
    scope, label = policy.scope_for_loaded(reg, [{"id": "fantasma"}])
    assert scope == [] and "fantasma" in label and "bloqueada" in label
    scope, _ = policy.scope_for_loaded(reg, [{"id": "ok"}, {"id": "fantasma"}])
    assert scope == []                                                       # el bloqueo domina sobre una skill sin restricción
    scope, _ = policy.scope_for_loaded(None, [{"id": "x"}])
    assert scope == []
    assert policy.scope_for_loaded(reg, [{"id": "ok"}])[0] is None           # conocida y sin declarar: hereda (sin cambios)
    assert policy.scope_for_loaded(reg, [])[0] is None


def test_bloqueo_se_aplica_en_check_url():
    import pytest
    scope, label = policy.scope_for_loaded(Reg(), [{"id": "fantasma"}])
    with policy.use_scope(scope, label), pytest.raises(policy.NetworkDenied):
        policy.check_url("https://api.ejemplo.test/x")
