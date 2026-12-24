"""VIS-06 — guardar un tema de memoria con control de conflictos: no se pisa lo que cambió mientras se editaba."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_conflicto_simulado_y_forzar(shared_client):
    c = shared_client
    r = c.post("/api/memory/profile/file/rewrite", json={"section": "tu", "file": "preferencias", "text": "dato uno\ndato dos"})
    assert r.status_code == 200
    # el editor abrió con estas líneas…
    base = ["dato uno", "dato dos"]
    # …y mientras tanto otra ventana cambia el tema
    assert c.post("/api/memory/profile/file/rewrite", json={"section": "tu", "file": "preferencias", "text": "dato uno\notro cambio"}).status_code == 200
    r = c.post("/api/memory/profile/file/rewrite", json={"section": "tu", "file": "preferencias", "text": "dato uno\nmío", "base": base})
    assert r.status_code == 409 and r.json()["code"] == "CONFLICT" and r.json()["current"] == ["dato uno", "otro cambio"]
    r = c.post("/api/memory/profile/file/rewrite", json={"section": "tu", "file": "preferencias", "text": "dato uno\nmío", "base": base, "force": True})
    assert r.status_code == 200
    r = c.post("/api/memory/profile/file/rewrite", json={"section": "tu", "file": "preferencias", "text": "final", "base": ["dato uno", "mío"]})
    assert r.status_code == 200                                   # base coincide → guarda sin conflicto


def test_el_editor_usa_el_indicador_comun():
    src = (ROOT / "frontend/src/components/MemoryFiles.jsx").read_text(encoding="utf-8")
    assert "<SaveIndicator" in src and "base: tm.lineas" in src and "ev('conflict')" in src and "ev('error')" in src
    ind = (ROOT / "frontend/src/components/SaveIndicator.jsx").read_text(encoding="utf-8")
    assert 'role="status" aria-live="polite"' in ind and "onOverwrite" in ind and "onDiscard" in ind and "onCompare" in ind
