"""VIS-07 — Enviar/Detener y Permitir no se mueven al aparecer avisos (actividad, aprobación, cola, adjunto, medidor y
la línea de estado del compositor). Capturas antes/después en la carpeta temporal del test."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/e2e"))


def test_controles_principales_quietos(tmp_path):
    from harness import stack
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium no disponible: {exc}")
    with stack(tmp_path, fake_ollama=True) as (port, ws):
        r = subprocess.run([sys.executable, str(ROOT / "tests/e2e/stability_flow.py"), str(port), str(ws), str(tmp_path / "shots")],
                           capture_output=True, text=True, timeout=200, cwd=str(ROOT / "tests/e2e"))
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    for n in ("estab-1-cola", "estab-2-reposo", "estab-3-adjunto", "estab-4-estado"):
        assert (tmp_path / "shots" / f"{n}.png").exists()


def test_estado_en_la_fila_de_la_pista_y_boton_traducido():
    src = (ROOT / "frontend/src/components/Chat.jsx").read_text(encoding="utf-8")
    assert 'class="vc-status vc-inline"' in src and src.count('class="vc-status') == 1
    assert "'Cancelar'" not in src and "Enviar (Enter)" not in src and "t('chat.send_enter')" in src
