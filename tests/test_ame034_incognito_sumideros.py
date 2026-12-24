"""AME-034: un canario del prompt en incógnito no llega al tracker MLOps ni a ningún fichero de datos."""
import logging
import pathlib

logging.disable(logging.CRITICAL)
CANARIO = "CANARIO-INCOGNITO-ZX81-sintetico"


class _Rec:
    def __init__(self):
        self.calls = []

    def start_run(self, *a, **k):
        self.calls.append((a, k))
        return "mlops-1"

    def __getattr__(self, name):                       # log_metrics, end_run, … no-op
        return lambda *a, **k: None


def _scan(root: pathlib.Path) -> list[str]:
    return [str(p) for p in root.rglob("*") if p.is_file() and CANARIO.encode() in p.read_bytes()]


def _run(tmp_path, monkeypatch, incognito: bool):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient

    from app import create_app
    rec = _Rec()
    with TestClient(create_app()) as c:
        c.app.state.mlops_tracker = rec
        c.post("/api/chat", json={"prompt": CANARIO, "stream": False, "incognito": incognito})
    return rec


def test_incognito_canario_ni_en_tracker_ni_en_disco(tmp_path, monkeypatch):
    rec = _run(tmp_path, monkeypatch, True)
    assert CANARIO not in repr(rec.calls)
    assert _scan(tmp_path) == []


def test_modo_normal_si_pasa_la_vista_previa_al_tracker(tmp_path, monkeypatch):
    rec = _run(tmp_path, monkeypatch, False)          # el control: el test anterior no es vacuo
    assert rec.calls and CANARIO in repr(rec.calls)
