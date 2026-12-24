"""Lote B5: la URL de Ollama sale de UN sitio (ollama_resolver.ollama_url); no hay defaults repartidos."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from app import ollama_resolver as res

APP = Path(__file__).resolve().parents[1] / "backend" / "app"
PERMITIDOS = {"ollama_resolver.py", "config.py"}


def test_11434_solo_aparece_en_el_resolutor_y_en_config():
    fuera = []
    for f in APP.rglob("*.py"):
        if f.name in PERMITIDOS and f.parent == APP:
            continue
        if "11434" in f.read_text(encoding="utf-8", errors="ignore"):
            fuera.append(str(f.relative_to(APP)))
    assert not fuera, f"URL de Ollama repetida en: {fuera}"


def test_ollama_url_prefiere_la_configuracion():
    s = SimpleNamespace(ollama_base_url="http://otro:9999/")
    assert res.ollama_url(s) == "http://otro:9999"


def test_ollama_url_sin_configuracion_usa_la_resuelta_y_si_no_el_primer_candidato(monkeypatch):
    monkeypatch.setattr(res, "_resolved_url", "http://127.0.0.1:5555")
    assert res.ollama_url(None) == "http://127.0.0.1:5555"
    monkeypatch.setattr(res, "_resolved_url", None)
    assert res.ollama_url(SimpleNamespace(ollama_base_url="")) == res.CANDIDATE_URLS[0]
    assert res.ollama_url() == res.CANDIDATE_URLS[0]


def test_is_ollama_url():
    assert res.is_ollama_url("http://localhost:11434/api/ps")
    assert not res.is_ollama_url("https://example.com/x") and not res.is_ollama_url("")


def test_el_almacen_de_memoria_ya_no_fija_una_url():
    from app.memory.store import SemanticMemoryStore
    import inspect
    assert inspect.signature(SemanticMemoryStore.__init__).parameters["ollama_url"].default is None
