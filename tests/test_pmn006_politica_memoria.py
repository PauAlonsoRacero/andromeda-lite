"""PMN-006 — Cuatro ejes independientes (historial, búsqueda, lectura, escritura de memoria), evaluados en el servidor por turno.

Presets: normal · historial sin memoria · memoria de solo lectura · temporal/incógnito. Pausar la REVISIÓN diferida no es pausar la
CAPTURA: son controles distintos (memory_review.json frente a esta política). La política nunca concede permisos de herramientas.
"""
import asyncio
from types import SimpleNamespace

import pytest

from app.agent.tools import ToolContext, ToolError
from app.memory import policy as mp
from app.memory import turn


class _Perfil:
    def __init__(self):
        self.hechos = {}

    def upsert_fact(self, k, v):
        self.hechos[k] = v

    def render(self):
        return "- vive en Badalona" if self.hechos or True else ""


class _Store:
    def __init__(self):
        self.guardado = []

    async def save(self, contenido, source="chat", category="general"):
        self.guardado.append(contenido)


def _state():
    return SimpleNamespace(memory_profile=_Perfil(), memory_store=_Store())


def _settings(tmp_path):
    return SimpleNamespace(memory_db_path=str(tmp_path / "m.db"))


def test_presets_y_chip():
    n = mp.resolve("normal", False)
    assert (n.history, n.search, n.read, n.write) == (True, True, True, True)
    h = mp.resolve("history_no_memory", False)
    assert (h.history, h.read, h.write) == (True, False, False)
    r = mp.resolve("read_only", False)
    assert (r.history, r.search, r.read, r.write) == (True, True, True, False)
    t = mp.resolve("temporary", False)
    assert (t.history, t.search, t.read, t.write) == (False, False, False, False)
    chip = r.chip()
    assert chip["mode"] == "read_only" and chip["write"] is False and chip["sources"] == ["perfil", "recuerdos", "conversaciones pasadas"]
    assert mp.resolve(None, False) == mp.resolve("normal", False)                         # sin campo: comportamiento histórico


def test_incognito_manda_y_valor_desconocido_falla_cerrado():
    assert mp.resolve("normal", True).mode == "temporary"
    d = mp.resolve("lo-que-sea", False)
    assert d.read is False and d.write is False and d.history is True                     # nunca abre memoria por un valor raro
    assert mp.resolve("normal", False, memory_write_enabled=False).write is False      # interruptor histórico enable_memory_write
    assert mp.from_request({"memory_mode": "read_only", "incognito": False}).write is False
    assert mp.from_request(SimpleNamespace(memory_mode="normal", incognito=True)).mode == "temporary"


def test_captura_respeta_escritura_y_sigue_igual_si_esta_activa(tmp_path):
    st = _state()
    asyncio.run(turn.extract_after_turn(st, _settings(tmp_path), "Me llamo Pau y vivo en Badalona"))
    assert st.memory_store.guardado and st.memory_profile.hechos                           # caracteriza el comportamiento actual
    st2 = _state()
    r = asyncio.run(turn.extract_after_turn(st2, _settings(tmp_path), "Me llamo Pau y vivo en Badalona", write=False))
    assert r is None and st2.memory_store.guardado == [] and st2.memory_profile.hechos == {}


def test_pausar_la_revision_no_pausa_la_captura(tmp_path):
    from app.memory import review as rv
    rv.save_config(tmp_path, {"enabled": False})
    st = _state()
    asyncio.run(turn.extract_after_turn(st, _settings(tmp_path), "Me llamo Pau"))
    assert st.memory_store.guardado                                                         # captura sigue; solo la revisión está suspendida
    assert mp.resolve("normal", False).write is True


def _ctx(policy, **extra):
    return ToolContext(workspace=None, chat_store=None, extra={"memory_profile": _Perfil(), "memory_store": None,
                                                                "memory_policy": policy.as_dict(), **extra})


def test_herramientas_respetan_el_mismo_contrato():
    from app.agent import memory_tools as mt
    ro = _ctx(mp.resolve("read_only", False))
    assert mt._deny(ro, "read") is False and mt._profile(ro) is not None                # leer sigue permitido
    for fn, args in ((mt._t_write, {"line": "dato nuevo largo"}), (mt._t_edit, {"old": "uno", "new": "dos largo"}),
                     (mt._t_forget, {"query": "uno"}), (mt._t_edit_block, {"label": "x", "op": "delete"})):
        with pytest.raises(ToolError):
            fn(ro, args)
    sin = _ctx(mp.resolve("history_no_memory", False))
    with pytest.raises(ToolError):
        mt._t_read(sin, {})
    with pytest.raises(ToolError):
        mt._t_search(sin, {"query": "algo"})
    assert mt.flush_available(sin) is False and mt.flush_available(ro) is False
    assert mt.flush_available(_ctx(mp.resolve("normal", False))) is True


def test_la_politica_no_concede_permisos():
    p = mp.resolve("normal", False)
    d = p.as_dict()
    assert set(d) == {"history", "search", "read", "write", "mode"}                        # solo memoria: ni herramientas, ni red, ni archivos
