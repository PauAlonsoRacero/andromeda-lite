"""Fase D3 — §4.13: compatibilidad con Ollama, panel Estado y actualizaciones verificables (F77)."""
import hashlib

from fastapi.testclient import TestClient

from app import create_app
from app.core import ollama_compat as oc
from app.routes import updates as up


def test_version_se_interpreta_con_sufijos():
    assert oc.parse_version("0.30.10") == (0, 30, 10)
    assert oc.parse_version("v0.40.7-rc0") == (0, 40, 7)
    assert oc.parse_version("raro") is None and oc.parse_version(None) is None


def test_ollama_antiguo_avisa_en_llano_y_dice_la_alternativa():
    r = oc.assess("0.2.0")
    msgs = " ".join(r["warnings"])
    assert not r["features"]["tools"]["ok"] and not r["features"]["embed"]["ok"]
    assert "anterior a 0.3.0" in msgs and "modo estructurado" in msgs and "busca por palabras" in msgs


def test_la_version_de_pau_cumple_los_minimos_y_no_tiene_aun_las_notas_0_40():
    r = oc.assess("0.30.10")
    assert all(f["ok"] for f in r["features"].values()) and r["warnings"] == []
    assert r["notes"] == []                                           # aún no es 0.35.1
    assert any("0.40.2" in t or "segundo plano" in t for t in r["if_you_update"])


def test_ollama_040_2_avisa_de_copias_de_modelos_y_de_bajar_de_version():
    notas = " ".join(oc.assess("0.40.6")["notes"])
    assert "segundo plano" in notas and "volver a descargar" in notas and "MLX" in notas


def test_version_desconocida_no_es_un_error():
    r = oc.assess(None)
    assert r["known"] is False and r["warnings"] and all(f["ok"] for f in r["features"].values())


def test_tabla_de_compatibilidad_en_docs_coincide_con_el_codigo():
    from pathlib import Path
    txt = (Path(__file__).resolve().parents[1] / "docs" / "ollama-compat.md").read_text(encoding="utf-8")
    for f in oc.FEATURES:
        if f.minimum:
            assert ".".join(map(str, f.minimum)) in txt


def test_panel_estado_sin_ollama(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    with TestClient(create_app()) as c:
        r = c.get("/api/status").json()
        assert r["ollama"]["url_ok"] is False and r["ollama"]["warnings"]
        assert {"disk", "memory", "databases", "last_backup", "kv_cache_type", "loaded_models"} <= set(r)
        assert r["last_backup"] is None and "Exportar todo" in r["backup_note"]
        c.post("/api/backup/export")
        assert c.get("/api/status").json()["last_backup"]["name"].startswith("andromeda-backup-")


# ── F77 ─────────────────────────────────────────────────────────────────────
def test_sha256sums_se_interpreta():
    h = hashlib.sha256(b"x").hexdigest()
    assert up.parse_sha256sums(f"{h}  Andromeda-Setup.exe\n{h} *otro.zip\nbasura\n") == {"Andromeda-Setup.exe": h, "otro.zip": h}


def test_solo_se_ofrecen_instaladores_de_esta_plataforma_con_su_huella():
    h = "a" * 64
    assets = [{"name": "Andromeda-Setup-win.exe", "size": 5, "browser_download_url": "u1"},
              {"name": "Andromeda-mac.zip", "size": 6, "browser_download_url": "u2"},
              {"name": "SHA256SUMS", "browser_download_url": "u3"}]
    r = up.pick_assets(assets, {"Andromeda-Setup-win.exe": h}, "win32")
    assert [a["name"] for a in r] == ["Andromeda-Setup-win.exe"] and r[0]["sha256"] == h
    assert [a["name"] for a in up.pick_assets(assets, {}, "darwin")] == ["Andromeda-mac.zip"]


def test_el_aviso_de_macos_sin_firmar_esta_presente_y_no_se_instala_solo():
    assert "no está firmada" in up.MANUAL["darwin"] and "SHA-256" in up.MANUAL["win32"]


def test_check_devuelve_notas_huellas_y_instalacion_manual(tmp_path, monkeypatch):
    import httpx as _h
    h = "b" * 64
    # REL-05: solo se ofrecen URLs del repositorio canónico; sin firma de SHA256SUMS el hash NO es de confianza
    d = "https://github.com/PauAlonsoRacero/andromeda-lite/releases/download/v9.9.9/"
    rel = {"tag_name": "v9.9.9", "html_url": "https://github.com/PauAlonsoRacero/andromeda-lite/releases/tag/v9.9.9", "body": "Novedades " * 300,
           "assets": [{"name": "Andromeda-Setup-win.exe", "size": 1, "browser_download_url": d + "a.exe"},
                      {"name": "Andromeda-mac.zip", "size": 1, "browser_download_url": d + "a.zip"},
                      {"name": "Andromeda-linux.AppImage", "size": 1, "browser_download_url": d + "a.AppImage"},
                      {"name": "SHA256SUMS", "browser_download_url": d + "SHA256SUMS"}]}

    def handler(req):
        if req.url.path.endswith("/releases/latest"):
            return _h.Response(200, json=rel)
        return _h.Response(200, text=f"{h}  Andromeda-Setup-win.exe\n{h}  Andromeda-mac.zip\n{h}  Andromeda-linux.AppImage\n")
    real = _h.AsyncClient
    monkeypatch.setattr(up.httpx, "AsyncClient", lambda *a, **k: real(*a, transport=_h.MockTransport(handler), **{x: y for x, y in k.items() if x != "transport"}))
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "d"))
    with TestClient(create_app()) as c:
        r = c.get("/api/updates/check").json()
    assert r["update_available"] and r["install"] == "manual" and r["channel"] == "stable"
    assert r["sha256sums_url"].endswith("/v9.9.9/SHA256SUMS") and r["notes_url"].endswith("/tag/v9.9.9")
    assert r["installers"] and all(i["sha256"] == h and i["hash_trusted"] is False for i in r["installers"])
    assert r["authenticity"] in ("unsigned", "no_key")
    assert 500 < len(r["notes"]) <= 2000 and r["manual_steps"]


# ── Fase 16.1 / 21: avisos de aceleración, sin afirmar lo que no se puede comprobar ──
def test_accel_mac_above_threshold_is_only_probable():
    r = oc.accel_advice("Darwin", "arm64", 48.0, [], "0.40.13")
    assert r["backend"] == "probable_mlx"
    codes = [n["code"] for n in r["notes"]]
    assert "mlx_probable" in codes and "backend_not_verifiable" in codes


def test_accel_mac_32gb_is_not_above_threshold():            # «más de 32 GB»: 32 exactos NO cumple
    r = oc.accel_advice("Darwin", "arm64", 32.0, [], "0.40.13")
    assert r["backend"] == "probable_metal" and any(n["code"] == "mlx_below_threshold" for n in r["notes"])


def test_accel_mac_old_version_or_unknown_ram_never_claims_mlx():
    assert oc.accel_advice("Darwin", "arm64", 64.0, [], "0.30.8")["backend"] != "probable_mlx"
    assert oc.accel_advice("Darwin", "arm64", None, [], "0.40.13")["backend"] == "unknown"


def test_accel_windows_cpu_and_split_warnings():
    r = oc.accel_advice("Windows", "AMD64", 16, [{"name": "m", "size": 100, "size_vram": 0}, {"name": "n", "size": 100, "size_vram": 60}], "0.40.13", [])
    codes = [n["code"] for n in r["notes"]]
    assert r["backend"] == "llama_cpp" and "win_no_npu" in codes and "win_no_gpu_detected" in codes
    assert "model_on_cpu" in codes and "model_split_cpu_gpu" in codes


def test_accel_full_gpu_has_no_model_warning():
    r = oc.accel_advice("Windows", "AMD64", 16, [{"name": "m", "size": 100, "size_vram": 100}], "0.40.13", ["NVIDIA RTX"])
    assert not any(n["code"] in ("model_on_cpu", "model_split_cpu_gpu") for n in r["notes"])


def test_aviso_si_hay_dos_modelos_cargados_a_la_vez():
    from app.core import ollama_compat as oc
    dos = [{"name": "a", "size": 5, "size_vram": 5}, {"name": "b", "size": 7, "size_vram": 7}]
    n = [x for x in oc.accel_advice("darwin", "arm64", 16, dos)["notes"] if x["code"] == "multiple_models_loaded"]
    assert n and n[0]["n"] == 2
    uno = oc.accel_advice("darwin", "arm64", 16, dos[:1])["notes"]
    assert not [x for x in uno if x["code"] == "multiple_models_loaded"]
