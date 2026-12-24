"""DBG W3 (maestro ver4.2 §7.1): saneamiento estructural verificable sin refactor. Cada prueba falla sin su cambio."""
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest
import yaml

RAIZ = Path(__file__).resolve().parents[1]


def _cs():
    spec = importlib.util.spec_from_file_location("check_size", RAIZ / "scripts/check_size.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _arbol(tmp_path, tam=None):
    (tmp_path / "backend/app").mkdir(parents=True)
    (tmp_path / "frontend/src/styles").mkdir(parents=True)
    (tmp_path / "frontend/src/i18n").mkdir(parents=True)
    (tmp_path / "backend/app/grande.py").write_text("x" * (tam or 40_000), encoding="utf-8")
    (tmp_path / "backend/app/chico.py").write_text("x" * 1000, encoding="utf-8")
    (tmp_path / "frontend/src/styles/a.css").write_text("x" * 70_000, encoding="utf-8")
    (tmp_path / "frontend/src/i18n/es.js").write_text("x" * 300_000, encoding="utf-8")       # i18n queda fuera del alcance
    return tmp_path


# ── DBG-052 (mecanismo) / DBG-054 ───────────────────────────────────────────────────────────────────────────────
def test_check_size_init_y_carraca(tmp_path):
    cs = _cs()
    r = _arbol(tmp_path)
    assert cs.main(["--root", str(r)]) == 1                                  # sin línea base falla cerrado
    assert set(cs.inicializar(r)) == {"backend/app/grande.py", "frontend/src/styles/a.css"}
    assert cs.main(["--root", str(r)]) == 0
    (r / "backend/app/grande.py").write_text("x" * 40_001, encoding="utf-8")   # crece 1 byte → falla
    assert cs.main(["--root", str(r)]) == 1
    (r / "backend/app/grande.py").write_text("x" * 39_000, encoding="utf-8")   # baja → pasa
    assert cs.main(["--root", str(r)]) == 0


def test_check_size_archivo_nuevo_grande_falla_y_css_tiene_tope_propio(tmp_path):
    cs = _cs()
    r = _arbol(tmp_path)
    cs.inicializar(r)
    (r / "backend/app/nuevo.py").write_text("x" * 31_000, encoding="utf-8")
    assert any("nuevo.py" in f for f in cs.comprobar(r))
    (r / "backend/app/nuevo.py").write_text("x" * 29_000, encoding="utf-8")
    (r / "frontend/src/styles/b.css").write_text("x" * 59_000, encoding="utf-8")      # 59 KB de CSS cabe (tope 60 KB)
    assert cs.comprobar(r) == []
    (r / "frontend/src/styles/b.css").write_text("x" * 62_000, encoding="utf-8")
    assert any("b.css" in f for f in cs.comprobar(r))


def test_check_size_update_solo_baja_y_init_no_se_repite(tmp_path):
    cs = _cs()
    r = _arbol(tmp_path)
    cs.inicializar(r)
    with pytest.raises(SystemExit):
        cs.inicializar(r)
    (r / "backend/app/grande.py").write_text("x" * 35_000, encoding="utf-8")
    assert cs.actualizar(r)["backend/app/grande.py"] == 35_000
    (r / "backend/app/grande.py").write_text("x" * 50_000, encoding="utf-8")
    assert cs.actualizar(r)["backend/app/grande.py"] == 35_000                # nunca sube
    (r / "backend/app/grande.py").write_text("x" * 1000, encoding="utf-8")
    assert "backend/app/grande.py" not in cs.actualizar(r)                    # ya cabe: sale de la línea base


def test_linea_base_real_existe_y_es_valida():
    base = json.loads((RAIZ / "docs/dev/size-baseline.json").read_text(encoding="utf-8"))
    assert base and all(isinstance(v, int) and v > 0 for v in base.values())
    assert "backend/app/harness/query_loop.py" in base and not any("/i18n/" in k for k in base)


def test_ci_ejecuta_la_carraca_y_el_aviso_de_arranque():
    ci = yaml.safe_load((RAIZ / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    runs = [p.get("run", "") for p in ci["jobs"]["lint"]["steps"]]
    assert "python scripts/check_size.py" in runs and "python scripts/check_size.py --startup" in runs


# ── DBG-058: aviso (no fallo) de funciones de arranque largas ───────────────────────────────────────────────────
def test_dbg058_avisa_de_funciones_de_mas_de_80_lineas_sin_fallar(tmp_path, capsys):
    cs = _cs()
    (tmp_path / "backend/app").mkdir(parents=True)
    cuerpo = "\n".join("    x = 1" for _ in range(90))
    (tmp_path / "desktop.py").write_text(f"def main():\n{cuerpo}\n\ndef corta():\n    pass\n", encoding="utf-8")
    assert cs.main(["--root", str(tmp_path), "--startup"]) == 0
    salida = capsys.readouterr().out
    assert "main()" in salida and "corta" not in salida


# ── DBG-016 (verificado): el commit dice «models/» pero no hay pesos en el repositorio ─────────────────────────
def test_dbg016_no_hay_pesos_ni_modelos_versionados():
    try:
        ficheros = subprocess.run(["git", "ls-files"], cwd=RAIZ, capture_output=True, text=True, check=True).stdout.splitlines()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("sin git")
    assert not [f for f in ficheros if f.lower().endswith((".gguf", ".safetensors", ".bin", ".pt", ".onnx")) or f.startswith("models/")]
    existentes = [RAIZ / f for f in ficheros if (RAIZ / f).is_file()]
    assert max(p.stat().st_size for p in existentes) < 5 * 1024 * 1024        # lo mayor del repo son capturas/iconos (~1,4 MB)


# ── DBG-022: el healthcheck no da por vivo un 503 que no es el «degradado» de /api/health ───────────────────────
def test_dbg022_healthcheck_distingue_degradado_de_otro_503():
    import sys
    sys.path.insert(0, str(RAIZ / "backend"))
    import healthcheck as hc

    class _E(Exception):
        pass
    import urllib.error

    def con(code, body):
        def op(url, timeout=0):
            raise urllib.error.HTTPError(url, code, "x", {}, __import__("io").BytesIO(body.encode()))
        return op
    import urllib.request as ur
    orig = ur.urlopen
    try:
        ur.urlopen = con(503, '{"status":"degraded"}')
        assert hc.vivo("http://x") is True
        ur.urlopen = con(503, '{"status":"down","uptime_seconds":3}')
        assert hc.vivo("http://x") is True
        ur.urlopen = con(503, '{"status":"error","detail":"proxy"}')
        assert hc.vivo("http://x") is False
        ur.urlopen = con(503, '[1]')
        assert hc.vivo("http://x") is False
    finally:
        ur.urlopen = orig
