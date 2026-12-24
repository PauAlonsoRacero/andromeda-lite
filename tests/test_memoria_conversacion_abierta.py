"""Las conversaciones abiertas usan la memoria actual después de editarla."""
import pytest

from app.memory.frozen import FrozenMemory
from app.memory.profile import MemoryProfile


@pytest.mark.parametrize("accion", [
    lambda p: p.clear(),
    lambda p: p.clear_facts(),
    lambda p: p.delete_fact("ciudad"),
    lambda p: p.forget_matching("olvida que vivo en Bolonia"),
    lambda p: p.replace_facts(["ciudad"], {}),
])
def test_la_conversacion_abierta_se_actualiza(tmp_path, monkeypatch, accion):
    fm = FrozenMemory()
    monkeypatch.setattr("app.memory.frozen._GLOBAL", fm)
    p = MemoryProfile(tmp_path / "perfil.json")
    p.upsert_fact("ciudad", "Vivo en Bolonia")
    p.set_core(["ciudad"])
    assert "Bolonia" in "".join(fm.get("c1", p))
    accion(p)
    assert "Bolonia" not in "".join(fm.get("c1", p))


def test_anadir_no_rehace_la_conversacion_abierta(tmp_path, monkeypatch):
    fm = FrozenMemory()
    monkeypatch.setattr("app.memory.frozen._GLOBAL", fm)
    p = MemoryProfile(tmp_path / "perfil.json")
    p.upsert_fact("ciudad", "Vivo en Bolonia")
    antes = fm.get("c1", p)
    p.upsert_fact("oficio", "Trabajo de panadero")
    assert fm.get("c1", p) == antes
