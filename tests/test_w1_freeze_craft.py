"""W1-3 — guía de craft congelada por conversación (ANDROMEDA_FREEZE_CRAFT=1): prefijo estable entre turnos; apagado = igual que antes."""
from __future__ import annotations

import pytest

from app.core import craft

TURNOS = ["crea una página web para mi cafetería con html y css", "ahora escribe un script en python que ordene una lista",
          "haz un documento word con el informe", "gracias"]


@pytest.fixture(autouse=True)
def limpio(monkeypatch):
    monkeypatch.delenv("ANDROMEDA_FREEZE_CRAFT", raising=False)
    craft.forget_frozen()
    yield
    craft.forget_frozen()


def _capas(conv: str, turno: str) -> list[dict]:
    """Imita routes/agent.py: capa base + guía (+ lo demás va detrás)."""
    capas = [{"role": "system", "content": "BASE"}]
    g = craft.guidance_for_conv(conv, turno)
    if g:
        capas.append({"role": "system", "content": g})
    return capas


def test_apagado_por_defecto_la_guia_cambia_con_cada_peticion():
    gs = [craft.guidance_for_conv("c1", t) for t in TURNOS]
    assert gs == [craft.guidance_for(t) for t in TURNOS] and len(set(gs)) == 4      # web, código, documento, vacía
    assert craft._FROZEN == {}


def test_congelada_el_prefijo_es_identico_en_todos_los_turnos(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_FREEZE_CRAFT", "1")
    capas = [_capas("c1", t) for t in TURNOS]
    assert all(c == capas[0] for c in capas) and capas[0][1]["content"] == craft.WEB_GUIDE


def test_conversaciones_distintas_no_se_mezclan(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_FREEZE_CRAFT", "1")
    assert craft.guidance_for_conv("a", TURNOS[0]) == craft.WEB_GUIDE
    assert craft.guidance_for_conv("b", TURNOS[1]) == craft.CODE_GUIDE
    assert craft.guidance_for_conv("a", TURNOS[1]) == craft.WEB_GUIDE and craft.guidance_for_conv("b", TURNOS[0]) == craft.CODE_GUIDE


def test_sin_guia_inicial_se_congela_la_primera_que_aparezca(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_FREEZE_CRAFT", "1")
    assert craft.guidance_for_conv("c", "hola") == ""
    assert craft.guidance_for_conv("c", TURNOS[1]) == craft.CODE_GUIDE
    assert craft.guidance_for_conv("c", TURNOS[0]) == craft.CODE_GUIDE


def test_sin_id_de_conversacion_real_no_congela(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_FREEZE_CRAFT", "1")
    assert craft.guidance_for_conv("agent", TURNOS[0]) == craft.WEB_GUIDE
    assert craft.guidance_for_conv("agent", TURNOS[1]) == craft.CODE_GUIDE and craft._FROZEN == {}


def test_la_ruta_usa_el_helper():
    from pathlib import Path
    src = (Path(__file__).parent.parent / "backend/app/routes/agent.py").read_text(encoding="utf-8")
    assert "guidance_for_conv(conv, _recent)" in src
