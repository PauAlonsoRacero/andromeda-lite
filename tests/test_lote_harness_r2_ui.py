"""Lote HARNESS-RONDA2 · (4) etiqueta de capacidad de herramientas en el selector rápido de modelo del chat (compacta, UNA petición
para todos los modelos) y (1) límites de generación en Ajustes (sección de LLM existente). i18n en los 6 idiomas."""
import json
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
FE = RAIZ / "frontend" / "src"
CLAVES = ["tl.s_native", "tl.s_structured", "tl.s_none", "tl.s_unverified", "gl.title", "gl.desc", "gl.tokens", "gl.time", "gl.none",
          "err.gen_limit_invalid"]


def test_reliability_varios_modelos_en_una_peticion(monkeypatch, tmp_path):
    from tests.test_desktop_path import _client
    c = _client(tmp_path, monkeypatch)
    from app.core import paths
    (paths.data_dir() / "model_profiles.json").write_text(json.dumps({
        "flint:40b": {"harness": {"ajustes": {"tool_mode": {"valor": "native"}}, "medido": {"native": {"exito": 0.96, "n": 54}}}},
        "phi3.5:3.8b": {"harness": {"ajustes": {"tool_mode": {"valor": "structured"}}, "medido": {"structured": {"exito": 0.51, "n": 135}}}}}),
        encoding="utf-8")
    r = c.get("/api/agent/reliability", params={"models": "flint:40b,phi3.5:3.8b,nuevo:1b"})
    assert r.status_code == 200, r.text
    lab = r.json()["labels"]
    assert lab["flint:40b"]["status"] == "native_verified"
    assert lab["phi3.5:3.8b"]["status"] == "unverified" and lab["nuevo:1b"]["status"] == "unverified"
    assert c.get("/api/agent/reliability").json().get("error_key") == "err.invalid_request"


def test_potencia_solo_niveles_y_medidas_en_biblioteca():
    src = (FE / "components" / "ChatSettings.jsx").read_text(encoding="utf-8")
    assert "<PowerSlider" in src and "cs.installed_now" not in src and "/api/agent/reliability" not in src
    library = (FE / "components" / "ModelExplorer.jsx").read_text(encoding="utf-8")
    assert "/api/agent/reliability" in library and "ModelClassBadge" in library
    chat = (FE / "components" / "Chat.jsx").read_text(encoding="utf-8")
    # 13-dic (rendimiento): ChatSettings se carga al abrir el panel (lazy); sigue montado de verdad en el chat
    assert ("import ChatSettings from './ChatSettings.jsx'" in chat or "const ChatSettings = lazy(() => import('./ChatSettings.jsx'))" in chat) and "<ChatSettings " in chat


def test_ajustes_no_exponen_limites_manuales_de_generacion():
    src = (FE / "components" / "SettingsPanel.jsx").read_text(encoding="utf-8")
    assert "saveGenLim" not in src and "num_predict" not in src and "max_call_seconds" not in src
    power = (FE / "components" / "ChatSettings.jsx").read_text(encoding="utf-8")
    assert "setPowerBoost(null)" in power and "model:props.forceModel,level:id" in power



def test_claves_en_los_seis_idiomas():
    for lang in ("es", "en", "ca", "fr", "de", "zh"):
        txt = (FE / "i18n" / f"{lang}.js").read_text(encoding="utf-8")
        for k in CLAVES:
            assert re.search(rf"'{re.escape(k)}'\s*:", txt), (lang, k)
