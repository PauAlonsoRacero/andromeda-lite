"""BOOT-01 (fase de diseño) — el animatic existe, es autónomo (sin red) y sigue las marcas del manifiesto."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "docs/dev/boot01-animatic.html").read_text(encoding="utf-8")


def test_autonomo_sin_recursos_externos():
    assert not re.search(r'(src|href)="https?://', HTML) and "fetch(" not in HTML
    assert 'src="data:image/png;base64,' in HTML and 'src="data:audio/wav;base64,' in HTML


def test_marcas_del_manifiesto_y_reglas_del_storyboard():
    man = json.loads((ROOT / "frontend/public/sounds/manifest.json").read_text(encoding="utf-8"))
    sync = next(s for s in man["sounds"] if s["id"] == "welcome_score")["sync_points_s"]
    assert json.dumps(sync) in HTML
    for x in ("prefers-reduced-motion", "'Escape'", "'Enter'", "dir = list[k][0] === 'ar' ? 'rtl'", "slowBackend", "a.currentTime"):
        assert x in HTML, x
