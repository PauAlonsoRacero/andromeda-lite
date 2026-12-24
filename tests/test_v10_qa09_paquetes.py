"""QA-09 · paquetes nativos: el recorrido de humo (arranque, instancia, primera ejecución, audio, persistencia) se ejecuta contra la
FUENTE (lo único ejecutable en Linux); el paquete real en macOS (WKWebView) y Windows (WebView2) sigue la lista manual."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import qa09_smoke_paquete as sm  # noqa: E402

DOC = ROOT / "docs/dev/qa09-paquetes-nativos.md"


@pytest.fixture(scope="module")
def resultado():
    return sm.comprobar(None, espera=90)


def test_el_humo_de_la_fuente_pasa(resultado):
    malos = [c for c in resultado["comprobaciones"] if c["estado"] == "falla"]
    assert resultado["ok"] and not malos, malos


def test_cubre_lo_que_pide_el_plan(resultado):
    ids = {c["id"] for c in resultado["comprobaciones"]}
    assert {"arranque_y_version", "identificador_de_instancia_cambia", "primera_ejecucion_datos_nuevos", "audio_manifiesto_y_wav",
            "persistencia_tras_cierre_brusco", "persistencia_tras_cierre_limpio", "sin_escrituras_fuera_de_datos"} <= ids


def test_lo_que_exige_ventana_queda_como_omitido_y_pendiente_a_mano(resultado):
    omit = {c["id"] for c in resultado["comprobaciones"] if c["estado"] == "omitido"}
    assert {"splash_y_bienvenida_visibles", "audio_audible"} <= omit and set(resultado["pendiente_manual"]) == omit


def test_no_toca_datos_reales(monkeypatch, tmp_path):
    visto = {}
    real = sm.Instancia._env

    def espia(self):
        e = real(self)
        visto.update(e)
        return e
    monkeypatch.setattr(sm.Instancia, "_env", espia)
    try:
        sm.comprobar(None, espera=1)                                              # espera mínima: solo interesa el entorno
    except Exception:  # noqa: BLE001
        pass
    for k in ("ANDROMEDA_DATA_DIR", "HOME", "USERPROFILE", "APPDATA"):
        assert "andromeda-qa09-" in visto[k], k


def test_un_paquete_que_no_arranca_falla_y_no_cuelga(tmp_path):
    malo = tmp_path / "falso"
    malo.write_text("#!/bin/sh\nexit 3\n")
    malo.chmod(0o755)
    r = sm.comprobar(str(malo), espera=10)
    assert r["ok"] is False and r["comprobaciones"][0]["id"] == "arranque" and "código 3" in r["comprobaciones"][0]["detalle"]


def test_el_resultado_se_archiva_por_release(resultado, tmp_path):
    ruta = sm.archivar(resultado, tmp_path)
    assert ruta.name.startswith(resultado["version"]) and resultado["sistema"].lower() in ruta.name
    assert json.loads(ruta.read_text(encoding="utf-8"))["version"] == resultado["version"]


def test_la_lista_manual_cubre_ambas_plataformas_y_lo_no_automatizable():
    t = DOC.read_text(encoding="utf-8")
    for palabra in ("WKWebView", "WebView2", "Splash", "Bienvenida", "identificador de instancia", "persistencia", "audio", "release_evidence/qa09"):
        assert palabra.lower() in t.lower(), palabra
    assert t.count("- [ ]") >= 20


def test_el_spec_empaqueta_lo_que_el_humo_exige():
    spec = (ROOT / "build_desktop.spec").read_text(encoding="utf-8")
    assert "welcome_scene.html" in spec and "first_run.py" in spec and '"frontend" / "dist"' in spec
    assert (ROOT / "frontend/public/sounds/manifest.json").exists()


def test_el_paquete_no_es_de_un_solo_archivo():
    """Un .app de un solo archivo arranca dos procesos: macOS enseña dos Andromedas y la primera no tiene ventana."""
    spec = (ROOT / "build_desktop.spec").read_text(encoding="utf-8")
    assert "exclude_binaries=True" in spec and "coll = COLLECT(exe, a.binaries, a.datas" in spec
    assert "coll = exe" not in spec
