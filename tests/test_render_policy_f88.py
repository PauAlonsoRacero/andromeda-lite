"""F88 — Política de renderizado (imágenes/enlaces) y CSP de la interfaz."""
import base64
import hashlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import create_app

FRONT = Path(__file__).resolve().parent.parent / "frontend"
INDEX = ("<html><head><title>x</title><script>window.__x = 1</script></head>"
         "<body><div id=root></div></body></html>")


def test_politica_de_render_en_node_con_jsdom():
    """Ejecuta test/markdown.test.mjs (10 casos). Se omite sin node o sin jsdom."""
    if not shutil.which("node") or not (FRONT / "node_modules" / "jsdom").exists():
        pytest.skip("node/jsdom no disponibles (npm ci en frontend/)")
    r = subprocess.run(["node", "--test", "test/markdown.test.mjs"], cwd=FRONT,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-1500:] + r.stderr[-500:]


def test_ningun_componente_usa_dompurify_a_pelo():
    """Todo Markdown pasa por services/markdown.js (si no, F88 reaparece)."""
    usos = []
    for f in (FRONT / "src").rglob("*.jsx"):
        t = f.read_text(encoding="utf-8")
        if "DOMPurify.sanitize" in t or "marked.parse" in t:
            usos.append(f.name)
    assert not usos, f"render de Markdown fuera de services/markdown.js: {usos}"


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(INDEX, encoding="utf-8")
    monkeypatch.setenv("ANDROMEDA_FRONTEND_DIST", str(dist))
    monkeypatch.delenv("ANDROMEDA_CSP", raising=False)
    monkeypatch.delenv("ANDROMEDA_CSP_EVAL", raising=False)
    return lambda: TestClient(create_app())


def test_index_lleva_csp_con_hash_del_script_inline(cliente):
    with cliente() as c:
        csp = c.get("/").headers["content-security-policy"]
    digest = base64.b64encode(hashlib.sha256(b"window.__x = 1").digest()).decode()
    assert f"'sha256-{digest}'" in csp
    script = re.search(r"script-src ([^;]+)", csp).group(1)
    assert "'unsafe-inline'" not in script and "'unsafe-eval'" not in script
    for regla in ("default-src 'self'", "img-src 'self' data: blob:", "connect-src 'self'",
                  "object-src 'none'", "base-uri 'none'", "font-src 'self' data:"):
        assert regla in csp


def test_csp_se_puede_apagar_o_pasar_a_solo_informe(cliente, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_CSP", "off")
    with cliente() as c:
        assert "content-security-policy" not in c.get("/").headers
    monkeypatch.setenv("ANDROMEDA_CSP", "report-only")
    with cliente() as c:
        h = c.get("/").headers
        assert "content-security-policy-report-only" in h
        assert "content-security-policy" not in h


def test_unsafe_eval_solo_si_el_escritorio_lo_pide(cliente, monkeypatch):
    """pywebview en WebKit (macOS) inyecta su puente con `new Function`: la CSP estricta lo rompía con EvalError."""
    monkeypatch.setenv("ANDROMEDA_CSP_EVAL", "1")
    with cliente() as c:
        script = re.search(r"script-src ([^;]+)", c.get("/").headers["content-security-policy"]).group(1)
    assert "'unsafe-eval'" in script and "'unsafe-inline'" not in script and "'self'" in script


def test_desktop_activa_unsafe_eval_fuera_de_windows():
    src = (Path(__file__).resolve().parents[1] / "desktop.py").read_text(encoding="utf-8")
    assert 'sys.platform != "win32"' in src and "ANDROMEDA_CSP_EVAL" in src


def test_dbg012_estilos_estrictos_son_opt_in(cliente, monkeypatch):
    """DBG-012: sin la variable no cambia nada; con ella se quita 'unsafe-inline' de las etiquetas <style>, no de los atributos."""
    monkeypatch.delenv("ANDROMEDA_CSP_STYLE", raising=False)
    with cliente() as c:
        csp = c.get("/").headers["content-security-policy"]
    assert "style-src 'self' 'unsafe-inline'" in csp and "style-src-elem" not in csp
    monkeypatch.setenv("ANDROMEDA_CSP_STYLE", "strict")
    with cliente() as c:
        csp = c.get("/").headers["content-security-policy"]
    reglas = dict(r.split(" ", 1) for r in csp.split("; "))
    assert reglas["style-src"] == "'self'" and reglas["style-src-elem"] == "'self'"
    assert reglas["style-src-attr"] == "'unsafe-inline'"
    assert "frame-ancestors 'self'" in csp and "object-src 'none'" in csp
