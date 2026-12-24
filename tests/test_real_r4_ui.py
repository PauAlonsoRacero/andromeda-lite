"""Tests de ui_e2e sin navegador: registro de flujos, comprobaciones estáticas y salida 2 sin Playwright (R4)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
for p in (str(REPO), str(REPO / "backend")):
    if p not in sys.path:
        sys.path.insert(0, p)

from scripts.real import ui_e2e  # noqa: E402


def test_hay_al_menos_40_flujos_con_ids_unicos_y_cobertura():
    ids = [f["id"] for f in ui_e2e.FLOWS]
    assert len(ids) >= 40 and len(ids) == len(set(ids))
    grupos = {f["group"] for f in ui_e2e.FLOWS}
    assert {"arranque", "chat", "code", "artefactos", "ajustes", "i18n", "visual", "teclado", "a11y", "red"} <= grupos
    assert {f"i18n_{l}_sin_claves_ni_cortes" for l in ui_e2e.LANGS} <= set(ids)            # los 6 idiomas
    assert {"red_backend_caido_en_mitad_del_chat", "red_error_500_en_listados", "red_timeout_lento"} <= set(ids)
    for tipo in ("docs", "slides", "sheet", "design", "whiteboard", "page"):
        assert f"artefacto_crear_{tipo}" in ids and f"artefacto_exportar_{tipo}" in ids and f"artefacto_agente_{tipo}" in ids


def test_static_only_pasa_sin_navegador(tmp_path):
    rc = ui_e2e.main(["--static-only", "--out", str(tmp_path)])
    casos = [json.loads(x) for x in (tmp_path / "ui_e2e.jsonl").read_text().splitlines()]
    assert rc == 0 and {c["case_id"] for c in casos} == {"i18n_paridad_6_idiomas", "selectores_estaticos"}
    assert all(c["ok"] for c in casos)


def test_sin_playwright_sale_con_2_y_explica(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(ui_e2e, "has_playwright", lambda: (False, "pip install playwright && python -m playwright install chromium"))
    assert ui_e2e.main(["--fake", "--out", str(tmp_path)]) == 2
    assert "playwright install chromium" in capsys.readouterr().err


def test_list_no_arranca_nada(capsys):
    assert ui_e2e.main(["--list"]) == 0
    assert "flujos" in capsys.readouterr().out
