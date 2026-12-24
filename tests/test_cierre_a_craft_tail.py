"""Cierre 9-dic · (3) ANDROMEDA_CRAFT_TAIL cableado en routes/agent.py: apagado = comportamiento anterior; encendido = prefijo estable en el turno 3."""
import re
from pathlib import Path

from app.agent import prefix_layers as pl

SRC = (Path(__file__).resolve().parents[1] / "backend/app/routes/agent.py").read_text(encoding="utf-8")
BASE = {"role": "system", "content": "BASE"}


def _prompt(turnos, guia, tail, monkeypatch):
    """Réplica fiel del montaje de routes/agent.py: capas + guía (según flag) + historial."""
    monkeypatch.setenv("ANDROMEDA_CRAFT_TAIL", "1" if tail else "0")
    capas, msgs = [BASE], list(turnos)
    if guia and not pl.tail_enabled():
        capas.append({"role": "system", "content": guia})
    if guia and pl.tail_enabled():
        capas, msgs = pl.place_guidance(capas, msgs, guia)
    return [*capas, *msgs]


def _prefijo_comun(a, b):
    n = 0
    for x, y in zip(a, b, strict=False):
        if x != y:
            break
        n += 1
    return n


HIST2 = [{"role": "user", "content": "hola"}, {"role": "assistant", "content": "qué tal"}, {"role": "user", "content": "cuéntame algo"}]
HIST3 = [*HIST2, {"role": "assistant", "content": "claro…"}, {"role": "user", "content": "hazme una web"}]
GUIA = "GUÍA WEB: calidad…"


def test_el_servidor_usa_el_helper_y_off_por_defecto(monkeypatch):
    assert "from app.agent import prefix_layers as _pl" in SRC and "_pl.place_guidance(capas, msgs, _guia)" in SRC
    assert len(re.findall(r"_pl\.tail_enabled\(\)", SRC)) == 2
    monkeypatch.delenv("ANDROMEDA_CRAFT_TAIL", raising=False)
    assert pl.tail_enabled() is False


def test_apagado_la_guia_rompe_el_prefijo_en_el_turno_3(monkeypatch):
    t2 = _prompt(HIST2, "", False, monkeypatch)                       # turno 2: aún sin guía
    t3 = _prompt(HIST3, GUIA, False, monkeypatch)                     # turno 3: la guía aparece tras la base
    assert _prefijo_comun(t2, t3) == 1                                # solo la base coincide: todo lo demás se reevalúa


def test_encendido_el_historial_anterior_queda_identico(monkeypatch):
    t2 = _prompt(HIST2, "", True, monkeypatch)
    t3 = _prompt(HIST3, GUIA, True, monkeypatch)
    assert _prefijo_comun(t2, t3) == len(t2)                          # el prompt entero del turno 2 es prefijo del turno 3: la caché KV se reutiliza
    assert t3[-2]["content"] == GUIA and t3[-1]["content"] == "hazme una web"


def test_apagado_es_identico_al_comportamiento_anterior(monkeypatch):
    assert _prompt(HIST3, GUIA, False, monkeypatch) == [BASE, {"role": "system", "content": GUIA}, *HIST3]
