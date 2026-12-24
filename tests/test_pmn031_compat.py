"""PMN-031/032 (backend) — informe de compatibilidad sin secretos y datos de onboarding honestos."""
import importlib.util
from pathlib import Path

from app.core import compat_report as cr, setup_wizard as sw

ROOT = Path(__file__).resolve().parents[1]


class FakeWinreg:
    HKEY_LOCAL_MACHINE, HKEY_CURRENT_USER = 1, 2

    def __init__(self, value):
        self.value = value

    def OpenKey(self, hive, sub):                                # noqa: N802
        if self.value is None:
            raise OSError("no existe")

        class K:
            def __enter__(s): return s
            def __exit__(s, *a): return False
        return K()

    def QueryValueEx(self, k, name):                             # noqa: N802
        return (self.value, 1)


def test_webview2_version_desde_registro_simulado_y_ausente():
    assert cr.webview_runtime("Windows", winreg=FakeWinreg("131.0.2903.51"))["version"] == "131.0.2903.51"
    r = cr.webview_runtime("Windows", winreg=FakeWinreg(None))
    assert r["engine"] == "WebView2" and r["version"] is None and r["source"] == "runtime_no_encontrado"


def test_mac_solo_declara_wkwebview_si_la_ventana_lo_confirma():
    assert cr.webview_runtime("Darwin")["engine"] == "unknown"
    assert cr.webview_runtime("Darwin", guilib="cocoa")["engine"] == "WKWebView"
    assert cr.webview_runtime("Linux")["engine"] == "unknown"


def test_informe_nunca_afirma_so_real_y_los_estados_son_cerrados():
    rep = cr.build(app_version="1.2.0", system="Linux", secrets_mode="file", providers={})
    assert rep["validated"]["real_os"] is False
    assert all(f["status"] in cr.STATUSES for f in rep["features"])
    ids = {f["id"]: f["status"] for f in rep["features"]}
    assert ids["secrets_keyring"] == "unsupported" and ids["power_sensors"] == "unknown" and ids["power_events_native"] == "unknown"
    assert cr.feat("x", "inventado")["status"] == "unknown"


def test_sin_secretos_ni_rutas_personales_en_el_texto_exportable():
    rep = cr.build(app_version="1.2.0 /Users/pau/app", system="Darwin", secrets_mode="keyring", providers={"pmset": True})
    txt = cr.to_text(rep, {"renderer": {"engine": "WKWebView", "note": "token=abc123456789"}, "layout": {"family": "qwerty"},
                           "features": [{"id": "clipboard_write", "status": "available"}]})
    assert "/Users/pau" not in txt and "abc123456789" not in txt and "[oculto]" in txt
    assert "real_os_validated=False" in txt and "clipboard_write" in txt
    assert "C:\\Users\\Ana\\x" not in cr.scrub("C:\\Users\\Ana\\x")


def test_endpoint_compat_y_onboarding(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient
    from app import create_app
    with TestClient(create_app()) as c:
        r = c.get("/api/diagnostics/compat").json()
        assert r["validated"]["real_os"] is False and r["runtime"]["python"]
        o = c.get("/api/diagnostics/onboarding").json()
        assert {p["id"] for p in o["presets"]} == {"isolated", "global", "chat", "coordinate", "code"} and o["demo"]
        p = c.get("/api/diagnostics/power").json()
        assert p["source"] in ("ac", "battery", "unknown") and "providers" in p
        assert c.post("/api/diagnostics/power", json={"event": "explota"}).status_code == 400
        assert c.post("/api/diagnostics/power", json={"event": "resume"}).status_code == 200


def test_onboarding_no_concede_poderes_y_no_declara_so_real():
    o = sw.onboarding()
    for p in o["presets"]:
        assert p["grants"] == [] and not (set(p) & set(sw.PRESET_FLAGS))
        assert p["memory"] in ("normal", "history_no_memory", "read_only", "temporary")        # solo políticas de memoria ya existentes
    assert all(f["real_os"] is False for f in o["features"])
    assert {"data", "review", "approval", "suspend"} == set(o["orientation"])


def test_estado_de_funciones_coincide_con_la_evidencia_del_repo():
    for f in sw.FEATURES:
        assert f["state"] in sw.STATES
        rank = sw.STATES.index(f["state"])
        if rank >= 1:
            assert f["code"] and all((ROOT / p).exists() for p in f["code"]), f["id"]
        if rank >= 2:
            assert f["wiring"] and all((ROOT / p).exists() for p in f["wiring"]), f["id"]
        if rank >= 3:
            assert f["tests"] and all((ROOT / p).exists() for p in f["tests"]), f["id"]
        if rank == 0:
            assert not f["code"] and not f["tests"], f"{f['id']}: si hay código ya no es roadmap"


def test_demo_de_memoria_es_sintetica_y_acaba_olvidando():
    ops = [s["op"] for s in sw.demo_memory_script()]
    assert ops[0] == "remember" and "correct" in ops and ops.count("forget") == 1 and ops[-1] == "ask"


def test_campana_nativa_no_afirma_nada_y_cita_comandos_que_existen():
    doc = (ROOT / "docs/pmn/CAMPANA-nativa.md").read_text(encoding="utf-8")
    assert "NO EJECUTADO" in doc and "PASA" not in doc.replace("PASA / FALLA / BLOQUEADA", "")
    filas = [ln for ln in doc.splitlines() if ln.startswith("| M") or ln.startswith("| W")]
    assert len(filas) >= 18 and all(ln.rstrip().endswith("| NO EJECUTADO |") for ln in filas)
    import re
    for ref in set(re.findall(r"(scripts[/\\][\w./\\-]+\.(?:py|sh|mjs)|RUN-WINDOWS\.bat)", doc)):
        assert (ROOT / ref.replace("\\", "/")).exists() or ref.startswith("scripts/gen-command-suite") and (ROOT / "frontend" / ref).exists(), ref
    assert "mktemp" in doc and "ANDROMEDA_DATA_DIR" in doc                          # nunca el perfil personal
