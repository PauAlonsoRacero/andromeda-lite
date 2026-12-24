"""BOOT-02 — estado de primera ejecución: cuatro escenarios, corrupto, controles y repetición."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("fr", ROOT / "backend/app/core/first_run.py")
fr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fr)


def test_1_instalacion_nueva_se_muestra(tmp_path):
    assert fr.decide(tmp_path, env={}) == {"show": True, "reason": "new"}


def test_2_actualizacion_se_muestra_una_vez(tmp_path):
    (tmp_path / "ui_state.json").write_text('{"andromeda_theme": "dark"}')
    assert fr.decide(tmp_path, env={}) == {"show": True, "reason": "upgrade"}
    rec = json.loads((tmp_path / "first_run.json").read_text())
    assert rec["install"] == "upgrade" and rec["welcome_seen"] is False
    fr.mark_started(tmp_path)
    fr.mark_seen(tmp_path)
    assert fr.decide(tmp_path, env={}) == {"show": False, "reason": "seen"}


def test_2b_vista_con_una_escena_anterior_se_repite_una_vez(tmp_path):
    """Las versiones previas cortaban la escena a los 1,8 s y la daban por vista."""
    (tmp_path / "first_run.json").write_text(json.dumps({"version": 1, "install": "upgrade", "welcome_seen": True, "skipped": True}))
    assert fr.decide(tmp_path, env={}) == {"show": True, "reason": "upgrade"}
    fr.mark_seen(tmp_path)
    assert fr.decide(tmp_path, env={})["show"] is False


def test_el_arranque_no_corta_la_escena_y_decide_antes_del_servidor():
    d = (ROOT / "desktop.py").read_text(encoding="utf-8")
    assert float(d.split("WELCOME_MAX_S = ")[1].split()[0]) >= 15 and "wait_scene(window.evaluate_js, WELCOME_MAX_S)" in d
    assert d.index("_show_welcome = welcome_decision()") < d.index("threading.Thread(target=run_backend")


def test_3_ya_vista(tmp_path):
    fr.mark_started(tmp_path)
    fr.mark_seen(tmp_path, "1.2.0")
    assert fr.decide(tmp_path, env={}) == {"show": False, "reason": "seen"}


def test_4_cierre_prematuro_se_repite(tmp_path):
    assert fr.decide(tmp_path, env={})["show"] is True
    fr.mark_started(tmp_path)                      # se mostró… y la app se cerró sin terminar
    (tmp_path / "ui_state.json").write_text("{}")  # aunque ya haya datos, no cuenta como actualización
    assert fr.decide(tmp_path, env={}) == {"show": True, "reason": "not_finished"}


def test_corrupto_como_nueva_sin_fallar(tmp_path):
    (tmp_path / "first_run.json").write_text("{no es json")
    (tmp_path / "ui_state.json").write_text("{}")
    assert fr.decide(tmp_path, env={}) == {"show": True, "reason": "corrupt"}
    (tmp_path / "first_run.json").write_text(json.dumps({"version": 99}))
    assert fr.decide(tmp_path, env={})["show"] is True


def test_controles_forzar_omitir_y_repetir_desde_acerca_de(tmp_path):
    fr.mark_seen(tmp_path)
    assert fr.decide(tmp_path, env={"ANDROMEDA_WELCOME": "force"})["show"] is True
    assert fr.decide(tmp_path, env={"ANDROMEDA_WELCOME": "skip"})["show"] is False
    fr.request_replay(tmp_path)
    assert fr.decide(tmp_path, env={}) == {"show": True, "reason": "replay"}
    fr.mark_seen(tmp_path, skipped=True)
    assert fr.decide(tmp_path, env={})["show"] is False


def test_escritura_atomica_y_solo_stdlib():
    src = (ROOT / "backend/app/core/first_run.py").read_text(encoding="utf-8")
    assert "os.replace(tmp, p)" in src and "fsync" in src
    assert "from app" not in src and "import app" not in src


def test_desktop_decide_antes_de_cargar_y_el_binario_lo_incluye():
    d = (ROOT / "desktop.py").read_text(encoding="utf-8")
    assert "def welcome_decision" in d and "first_run.py" in d
    spec = (ROOT / "build_desktop.spec").read_text(encoding="utf-8")
    assert '"first_run.py"' in spec or "first_run.py" in spec


def test_rutas_de_bienvenida(shared_client):
    r = shared_client.get("/api/health/welcome")
    assert r.status_code == 200 and set(r.json()) == {"seen", "install", "replay"}
    assert shared_client.post("/api/health/welcome/replay", json={}).json() == {"replay": True}
    assert shared_client.get("/api/health/welcome").json()["replay"] is True


def test_ajuste_para_verla_otra_vez():
    sp = (ROOT / "frontend/src/components/SettingsPanel.jsx").read_text(encoding="utf-8")
    assert "/api/health/welcome/replay" in sp and "t('wel.btn')" in sp


def test_lo_que_no_se_ve_no_gasta_el_tiempo_de_la_escena():
    """Con la pantalla bloqueada o la ventana tapada la escena espera; si no llega a verse, no se da por vista."""
    from app.core import first_run

    pasos = iter(["hidden"] * 4 + ["", "done"])
    assert first_run.wait_scene(lambda js: next(pasos), 0.4, hidden_max=5) == "done"
    assert first_run.wait_scene(lambda js: "hidden", 5, hidden_max=0.3) == "unseen"
    assert first_run.wait_scene(lambda js: "", 0.3) == ""
    assert '"unseen"' in (ROOT / "desktop.py").read_text(encoding="utf-8")
