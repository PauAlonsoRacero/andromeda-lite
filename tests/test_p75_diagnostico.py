"""P75 — diagnóstico local y perfil de recursos."""
import json
from types import SimpleNamespace

from app.core import diagnosis as dg


def test_modelo_ausente_y_proveedor_caido(tmp_path):
    r = dg.run(data_dir=tmp_path, tags=None, wanted=["gemma3:27b"])
    assert r["models"]["provider"]["valor"] == "caído" and r["models"]["missing"]["clase"] == "desconocido"
    assert [a["id"] for a in r["actions"]] == ["arrancar-ollama"] and all(a["requiere_autorizacion"] for a in r["actions"])
    r = dg.run(data_dir=tmp_path, tags={"models": [{"name": "llama3:8b"}]}, wanted=["gemma3:27b", "llama3"])
    assert r["models"]["missing"]["valor"] == ["gemma3:27b"] and r["actions"][0]["id"] == "descargar-gemma3:27b"


def test_permisos_insuficientes_y_disco(tmp_path, monkeypatch):
    import shutil
    monkeypatch.setattr(shutil, "disk_usage", lambda p: SimpleNamespace(free=5e8, total=1e12, used=1e12 - 5e8))
    r = dg.run(data_dir=tmp_path, tags={"models": []}, wanted=[])
    assert r["disk"]["saturado"] is True and "liberar-disco" in [a["id"] for a in r["actions"]]
    d = dg.permissions("/proc/no-se-puede")                   # no escribible
    assert d["data_dir_writable"]["valor"] is False


def test_hardware_incompleto_es_desconocido_y_metal_es_estimado(monkeypatch):
    h = dg.hardware(None)
    assert all(v["clase"] == "desconocido" for v in h.values())
    hw = SimpleNamespace(os="Darwin", cpu_model="M4 Max", ram_total_gb=48.0, ram_available_gb=20.0, acceleration="metal",
                         total_vram_gb=36.0)
    h = dg.hardware(hw)
    assert h["vram_gb"]["clase"] == "estimado" and h["ram_total_gb"]["clase"] == "observado"
    monkeypatch.setenv("ANDROMEDA_HOST_VRAM_GB", "24")
    assert dg.hardware(hw)["vram_gb"]["fuente"] == "ANDROMEDA_HOST_VRAM_GB"
    hw2 = SimpleNamespace(os="Linux", cpu_model="", ram_total_gb=0, ram_available_gb=None, acceleration="", total_vram_gb=0)
    monkeypatch.delenv("ANDROMEDA_HOST_VRAM_GB")
    assert dg.hardware(hw2)["cpu"]["clase"] == "desconocido" and dg.hardware(hw2)["vram_gb"]["clase"] == "desconocido"


def test_configuracion_solicitada_distinta_de_la_efectiva(tmp_path):
    r = dg.run(data_dir=tmp_path, tags={"models": []}, wanted=[], requested={"sandbox": "required", "num_ctx": 32768},
               effective={"sandbox": "none", "num_ctx": 8192}, sandbox_kind="none")
    assert {d["ajuste"] for d in r["diffs"]} == {"sandbox", "num_ctx"}
    assert any(a["id"] == "ajuste-sandbox" for a in r["actions"])


def test_perfil_separa_harness_modelo_kv_y_no_estima():
    p = dg.profile({"prompt_build_ms": 12.5, "eval_ms": 900, "prompt_eval_ms": 300})
    assert p["harness_ms"]["valor"] == 12.5 and p["model_ms"]["valor"] == 1200 and p["kv_ms"]["clase"] == "desconocido"
    assert dg.profile(None)["model_ms"]["clase"] == "desconocido"


def test_informe_exportado_sin_secretos(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_HOST_VRAM_GB", "8")
    hw = SimpleNamespace(os="Linux", cpu_model="x", ram_total_gb=16, ram_available_gb=8, acceleration="cuda", total_vram_gb=8)
    r = dg.run(data_dir=tmp_path, tags={"models": [{"name": "m"}]}, wanted=[], requested={"k": "api_key=sk-" + "a" * 30},
               effective={"k": "otro"}, transport="sse")
    p = dg.export(r, tmp_path / "diag.json")
    txt = p.read_text()
    assert "sk-" + "a" * 30 not in txt and json.loads(txt)["nota"]


def test_ruta_local_no_repara_y_clasifica(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    app = create_app()
    with TestClient(app) as c:
        r = c.get("/api/diagnostics/local?export=1", headers={"Authorization": f"Bearer {app.state.session_token}"})
        assert r.status_code == 200
        d = r.json()
        assert d["models"]["provider"]["valor"] in ("ok", "caído") and all(a["requiere_autorizacion"] for a in d["actions"])
        assert d["export_path"].endswith("diagnostico-local.json")
