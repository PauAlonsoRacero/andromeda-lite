"""PERF-2 (a): el diagnóstico escribe con un único escritor con búfer y no pierde líneas.

Antes cada evento abría el JSONL (≈13 aperturas y 26 chmod por mensaje). Ahora se vacía al final del turno, cada
_FLUSH_LINES líneas, por tiempo (≤ _FLUSH_S) y al cerrar (atexit / apagado de la app).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app.observability import diagnostics as diag

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def registro(tmp_path, monkeypatch):
    diag.flush()                                    # nada pendiente de otro test acaba en esta carpeta
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(diag, "_enabled", True)
    diag.set_content_logging(False)
    diag.set_incognito(False)
    yield tmp_path / "logs" / "diagnostics.jsonl"
    diag.flush()


def _lineas(f: Path) -> list[dict]:
    return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []


def test_muchas_escrituras_concurrentes_llegan_todas_y_en_orden_por_hilo(registro):
    hilos, por_hilo = 8, 700                         # 5600 eventos: cruza muchas veces el umbral de líneas
    def escribir(h):
        for i in range(por_hilo):
            diag.log("perf", f"h{h}", data={"h": h, "i": i})
    ts = [threading.Thread(target=escribir, args=(h,)) for h in range(hilos)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    diag.flush()
    evs = _lineas(registro)
    assert len(evs) == hilos * por_hilo
    for h in range(hilos):
        assert [e["data"]["i"] for e in evs if e["data"].get("h") == h] == list(range(por_hilo))
    seqs = [e["seq"] for e in evs]
    assert len(set(seqs)) == len(seqs)


def test_abre_el_archivo_una_vez_por_vaciado_no_por_evento(registro, monkeypatch):
    aperturas = []
    real = os.open
    monkeypatch.setattr(diag.os, "open", lambda *a, **k: (aperturas.append(a[0]), real(*a, **k))[1])
    for i in range(13):                              # un mensaje típico
        diag.log("chat", f"paso {i}")
    assert aperturas == []                           # nada en disco todavía: está en el búfer
    diag.flush()                                     # fin de turno
    assert len(aperturas) == 1 and len(_lineas(registro)) == 13


def test_umbral_de_lineas_vacia_solo(registro, monkeypatch):
    monkeypatch.setattr(diag, "_FLUSH_LINES", 5)
    for i in range(5):
        diag.log("chat", f"e{i}")
    assert len(_lineas(registro)) == 5               # sin flush explícito


def test_temporizador_vacia_sin_mas_eventos(registro, monkeypatch):
    monkeypatch.setattr(diag, "_FLUSH_S", 0.05)
    diag.log("chat", "suelto")
    for _ in range(100):
        if registro.exists():
            break
        time.sleep(0.02)
    assert [e["event"] for e in _lineas(registro)] == ["suelto"]


def test_cada_linea_va_a_la_carpeta_en_la_que_se_registro(tmp_path, monkeypatch, registro):
    diag.log("chat", "en A")
    otra = tmp_path / "otra"
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(otra))
    diag.log("chat", "en B")
    diag.flush()
    assert [e["event"] for e in _lineas(registro)] == ["en A"]
    assert [e["event"] for e in _lineas(otra / "logs" / "diagnostics.jsonl")] == ["en B"]


def test_file_path_y_borrar_ven_lo_pendiente(registro):
    diag.log("chat", "pendiente")
    assert "pendiente" in Path(diag.file_path()).read_text(encoding="utf-8")
    diag.log("chat", "otro")
    assert diag.delete_files() == 1 and not registro.exists()
    diag.flush()
    assert not registro.exists()                     # lo pendiente se borró con el archivo, no reaparece


def test_al_salir_el_proceso_no_se_pierde_nada(tmp_path):
    """atexit: un proceso que registra y termina sin flush explícito deja todas sus líneas."""
    env = {**os.environ, "ANDROMEDA_DATA_DIR": str(tmp_path), "ANDROMEDA_DIAGNOSTICS": "1",
           "PYTHONPATH": str(ROOT / "backend")}
    codigo = ("from app.observability import diagnostics as d\n"
              "for i in range(1000): d.log('x', f'e{i}')\n")
    subprocess.run([sys.executable, "-c", codigo], env=env, check=True, timeout=60)
    evs = _lineas(tmp_path / "logs" / "diagnostics.jsonl")
    assert [e["event"] for e in evs] == [f"e{i}" for i in range(1000)]


def test_el_chat_y_el_apagado_vacian():
    chat = (ROOT / "backend/app/routes/chat.py").read_text(encoding="utf-8")
    app = (ROOT / "backend/app/__init__.py").read_text(encoding="utf-8")
    assert "_dgf.flush()" in chat and "_diag_close.flush()" in app
