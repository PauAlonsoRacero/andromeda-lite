"""La memoria en modo agente: «recuerda que…» se guarda tras el turno y «olvida que…» se ejecuta antes de responder."""
import asyncio
from types import SimpleNamespace

from app.memory.profile import MemoryProfile
from app.memory.turn import before_turn, extract_after_turn


def _state(tmp_path):
    return SimpleNamespace(memory_profile=MemoryProfile(tmp_path / "perfil.json"), memory_store=None)


def _settings():
    return SimpleNamespace()


def test_recuerda_que_se_guarda_en_modo_agente(tmp_path):
    st = _state(tmp_path)
    asyncio.run(extract_after_turn(st, _settings(), "Recuerda que prefiero respuestas cortas"))
    assert any("respuestas cortas" in v.lower() for v in st.memory_profile.get()["facts"].values())


def test_olvida_que_borra_antes_de_responder_y_avisa(tmp_path):
    st = _state(tmp_path)
    st.memory_profile.upsert_fact("gustos:azul", "Me gusta el color azul")
    aviso = asyncio.run(before_turn(st, "olvida que me gusta el azul", False))
    assert aviso and "olvidado" in aviso.lower()
    assert not st.memory_profile.get()["facts"]


def test_una_orden_de_memoria_no_se_guarda_como_dato(tmp_path):
    st = _state(tmp_path)
    asyncio.run(extract_after_turn(st, _settings(), "olvida que me gusta el color negro"))
    assert not st.memory_profile.get()["facts"]


def test_incognito_no_toca_la_memoria(tmp_path):
    st = _state(tmp_path)
    st.memory_profile.upsert_fact("gustos:azul", "Me gusta el color azul")
    assert asyncio.run(before_turn(st, "olvida que me gusta el azul", True)) is None
    assert st.memory_profile.get()["facts"]
