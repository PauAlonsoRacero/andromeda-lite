"""F87 — catálogo vivo: etiquetas válidas, licencia en todas las fichas y comprobador semanal."""
from _i18n import i18n_text  # VIS-11: textos en frontend/src/i18n/<idioma>.js
import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app.core.model_catalog import CATALOG, get_catalog  # noqa: E402

spec = importlib.util.spec_from_file_location("check_model_catalog", ROOT / "scripts" / "check_model_catalog.py")
chk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chk)


def test_toda_ficha_tiene_licencia_y_se_expone():
    assert all(m.get("license") for m in CATALOG)
    assert all(m.get("license") for m in get_catalog())


def test_etiquetas_bien_formadas_y_unicas():
    nombres = [m["name"] for m in CATALOG]
    assert len(nombres) == len(set(nombres))
    assert all(re.fullmatch(r"[a-z0-9][a-z0-9._/-]*(:[A-Za-z0-9._-]+)?", n) for n in nombres), nombres


def test_comprobador_clasifica():
    est = {"a:1": True, "b:2": False, "c:3": None, "gemma:2b": True}
    r = chk.check(list(est), fetch=lambda n: est[n])
    assert r["ok"] == ["a:1", "gemma:2b"] and r["missing"] == ["b:2"] and r["unknown"] == ["c:3"] and r["obsolete"] == ["gemma:2b"]
    assert chk.check(["mal formato"], offline=True)["bad_format"] == ["mal formato"]


def test_sin_red_no_cuenta_como_fallo():
    assert chk.check(["x:1"], fetch=lambda n: None)["missing"] == []


def test_split_tag():
    assert chk.split_tag("qwen3:8b") == ("qwen3", "8b") and chk.split_tag("llama") == ("llama", "latest")


def test_main_offline_ok():
    assert chk.main(["--offline"]) == 0


def test_workflow_semanal_fijado_por_sha():
    y = (ROOT / ".github" / "workflows" / "model-catalog.yml").read_text(encoding="utf-8")
    assert "schedule" in y and "permissions:" in y
    assert all(re.search(r"@[0-9a-f]{40}", ln) for ln in y.splitlines() if "uses:" in ln)


def test_ui_muestra_la_licencia():
    jsx = (ROOT / "frontend/src/components/ModelExplorer.jsx").read_text(encoding="utf-8")
    assert "m.license" in jsx and "mex.license" in i18n_text()


def test_guardia_de_licencias_acepta_el_catalogo_actual():
    assert chk.check_licenses(CATALOG) == []


def test_guardia_de_licencias_rechaza_prohibidos():
    malos = [
        {"name": "jina-reranker-v2:latest", "family": "Jina", "license": "Apache 2.0"},      # prohibido por nombre
        {"name": "x:1b", "family": "X", "license": "CC BY-NC 4.0"},                           # no comercial
        {"name": "embeddinggemma:300m", "family": "Gemma", "license": "Gemma"},               # prohibido por nombre
        {"name": "y:7b", "family": "Y", "license": "Research only"},
        {"name": "z:3b", "family": "Z", "license": ""},                                       # sin licencia
        {"name": "ok:7b", "family": "Ok", "license": "MIT"},
    ]
    r = chk.check_licenses(malos)
    nombres = {line.split(":")[0] for line in r}
    assert nombres == {"jina-reranker-v2", "x", "embeddinggemma", "y", "z"} and "ok" not in nombres


def test_main_sale_con_1_si_hay_licencia_prohibida(monkeypatch):
    import app.core.model_catalog as mc
    monkeypatch.setattr(mc, "CATALOG", [{"name": "x:1b", "family": "X", "license": "CC BY-NC 4.0"}])
    assert chk.main(["--offline"]) == 1
