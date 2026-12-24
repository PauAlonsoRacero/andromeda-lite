"""BOOT-03 — Splash 1.2: selección por diseño/modo/idioma, sin recursos externos, progreso de etapas reales y error
con el mismo estilo. desktop.py se importa en un subproceso (redirige su salida y fija variables al importarse)."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(tmp_path, codigo):
    env = {**os.environ, "HOME": str(tmp_path), "APPDATA": str(tmp_path), "XDG_DATA_HOME": str(tmp_path)}
    env.pop("ANDROMEDA_DATA_DIR", None)
    r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, %r)\n" % str(ROOT) + codigo], env=env,
                       capture_output=True, text=True, timeout=60, cwd=str(tmp_path))
    return json.loads((tmp_path / "out.json").read_text()), r


def test_seleccion_por_diseno_modo_e_idioma(tmp_path):
    out, r = _run(tmp_path, """
import json, desktop as d
d.DATA_DIR.mkdir(parents=True, exist_ok=True)
res = {}
for nombre, est in [("nuevo", None), ("12osc", {"andromeda_design": "1.2"}), ("12cla", {"andromeda_design": "1.2", "andromeda_theme": "light"}),
                    ("11", {"andromeda_design": "1.1"}), ("10", {"andromeda_design": "1.0"})]:
    f = d.DATA_DIR / "ui_state.json"
    if est is None:
        f.unlink(missing_ok=True)
    else:
        f.write_text(json.dumps(est), encoding="utf-8")
    res[nombre] = d.build_splash_html()
res["lang"] = d._LANG
json.dump(res, open("out.json", "w"))
""")
    assert 'class="mark"' in out["nuevo"] and 'class="mark"' in out["12osc"]
    assert '<body class="light">' in out["12cla"] and '<body class="">' in out["12osc"]
    assert out["11"] == out["10"] == out["12osc"]
    for h in (out["nuevo"], out["12cla"]):
        assert "__SPLASH" not in h and f'lang="{out["lang"]}"' in h
        assert not re.search(r'(src|href)="https?://', h) and "@import" not in h and "url(http" not in h
        assert "function setStage" in h and 'role="progressbar"' in h and "aria-valuenow" in h and "function splashExit" in h
        assert "prefers-reduced-motion" in h


def test_error_con_el_estilo_de_12_y_accesible(tmp_path):
    out, r = _run(tmp_path, """
import json, desktop as d
d.DATA_DIR.mkdir(parents=True, exist_ok=True)
(d.DATA_DIR / "ui_state.json").write_text(json.dumps({"andromeda_design": "1.2"}), encoding="utf-8")
d._backend_error.append("fallo <script>x</script>")
json.dump({"h": d.error_html()}, open("out.json", "w"))
""")
    h = out["h"]
    assert 'role="alert"' in h and "--a1" in h and "&lt;script&gt;" in h and "<script>x" not in h


def test_textos_en_seis_idiomas_y_1011_intactos():
    src = (ROOT / "desktop.py").read_text(encoding="utf-8")
    for k in ("close", "progress", "err_title", "err_hint", "err_copy"):
        bloque = re.search(r'"%s":\s*\{([^}]*)\}' % k, src).group(1)
        assert all(f'"{l}"' in bloque for l in ("en", "es", "de", "zh", "fr", "ca")), k
    base = (ROOT.parent / "base" / "desktop.py")
    if base.exists():
        b = base.read_text(encoding="utf-8")
        for nombre in ("SPLASH_HTML", "SPLASH_HTML_11"):
            pat = re.compile(r'^%s = """(.*?)"""' % nombre, re.S | re.M)
            assert pat.search(b).group(1) == pat.search(src).group(1), f"{nombre} cambió"


def test_splash12_usa_logo_y_fuente_reales(tmp_path):
    import base64
    out, _r = _run(tmp_path, """
import json, desktop as d
d.DATA_DIR.mkdir(parents=True, exist_ok=True)
json.dump({"h": d.build_splash_html()}, open("out.json", "w"))
""")
    h = out["h"]
    assert base64.b64encode((ROOT / "frontend/public/andromeda-logo.png").read_bytes()).decode() in h
    assert '<img class="mark"' in h and "<svg" not in h
    assert "font-family:'Playfair Display',Georgia,serif" in h


def test_controles_nativos_no_esperan_a_webkit_en_el_hilo_de_cocoa(tmp_path):
    out, _ = _run(tmp_path, """
import desktop as d
import json
from types import SimpleNamespace
from threading import Event, current_thread, main_thread
loaded, sent = Event(), Event()
calls = []
def evaluate(js):
    calls.append([current_thread() is main_thread(), 'andromeda-native-controls' in js])
    sent.set()
api = d.WindowApi()
api._win = SimpleNamespace(events=SimpleNamespace(loaded=loaded), evaluate_js=evaluate)
api._notify_native_controls(True)
loaded.set()
api._notify_native_controls(True)
sent.wait(2)
json.dump(calls, open("out.json", "w"))
""")
    assert out == [[False, True]]
