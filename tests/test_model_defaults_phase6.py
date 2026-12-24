"""Fase 6: tabla de modelos por defecto, memoria disponible, «qué cabe», perfil conservador y Apple Silicon. Pesos: NO verificados en 12/16 GB."""
from types import SimpleNamespace as NS

import pytest

from app.models import defaults as d


def hw(**k):
    base = dict(os="Linux", acceleration="cpu", gpus=[], total_vram_gb=0.0, ram_total_gb=16.0, ram_available_gb=12.0)
    base.update(k)
    return NS(**base)


def cuda(gb, n=1):
    return hw(acceleration="cuda", gpus=[{"name": "GPU", "vram_total_gb": gb}] * n, total_vram_gb=gb * n)


def test_table_file_is_valid_and_every_row_is_marked_unverified():
    t = d.load_table()
    assert t["max_weight_fraction"] == 0.6 and t["rows"]
    assert all(r["verified"] is False and "license" in r for r in t["rows"])
    assert t["embeddings"]["model"] == "qwen3-embedding:0.6b"           # 01-dic: valor por defecto = primero de embeddings.PRIORITY
    prev = 0
    for r in t["rows"]:
        assert r["min_gb"] >= prev
        prev = r["min_gb"]


# 01-dic (CATALOGO-GAMAS-01DIC): valores por defecto de la generación nueva (phi3.5 → phi4-mini, gemma3:27b → gemma4:31b)
@pytest.mark.parametrize("gb,model", [(4, "phi4-mini:3.8b"), (8, "phi4-mini:3.8b"), (12, "gemma4:12b"), (16, "gemma4:12b"), (24, "gpt-oss:20b"), (48, "gemma4:31b")])
def test_default_model_by_memory(gb, model):
    assert d.pick_default(gb)["model"] == model


def test_boundaries_follow_the_table():
    assert d.pick_default(9.99)["model"] == "phi4-mini:3.8b" and d.pick_default(10)["model"] == "gemma4:12b"
    assert d.pick_default(19.99)["model"] == "gemma4:12b" and d.pick_default(20)["model"] == "gpt-oss:20b"


def test_weight_must_fit_in_60_percent_else_uses_installed():
    r = d.pick_default(10, installed={"qwen3:4b": 2.5, "llama3:70b": 40.0})            # gemma4:12b = 7.6 GB > 6 GB
    assert r["model"] == "qwen3:4b" and r["source"] == "installed" and r["download_gb"] == 0.0


def test_warning_when_nothing_fits():
    assert "AVISO" in d.pick_default(10, installed={"big:70b": 40.0})["note"]


def test_installed_row_costs_no_download():
    assert d.pick_default(16, installed={"gemma4:12b": 7.6})["download_gb"] == 0.0
    assert d.pick_default(16)["download_gb"] == 7.6


def test_result_says_unverified():
    assert "no verificado" in d.pick_default(16)["unverified"]


def test_budget_nvidia_uses_largest_gpu_not_sum():
    b = d.memory_budget(cuda(12, n=2))
    assert b.gb == 12 and b.kind == "vram" and "no se suman" in b.note


def test_budget_apple_silicon_is_70_percent_and_flagged_as_assumption():
    b = d.memory_budget(hw(os="Darwin", acceleration="metal", ram_total_gb=48.0), machine="arm64")
    assert b.gb == pytest.approx(33.6, abs=0.1) and b.kind == "unified" and "SUPOSICIÓN" in b.note and b.uncertain


def test_budget_cpu_only_is_half_of_available_ram():
    assert d.memory_budget(hw()).gb == 6.0


def test_27b_q4_does_not_fit_16gb_but_fits_48gb_mac():
    assert d.fits(17.0, 27, 8192, 16.0).verdict == "no_cabe"
    mac = d.memory_budget(hw(os="Darwin", acceleration="metal", ram_total_gb=48.0), machine="arm64").gb
    assert d.fits(17.0, 27, 8192, mac).verdict in ("cabe", "justo")


def test_fit_is_always_marked_uncertain_and_shows_context():
    f = d.fits(7.6, 12, 4096, 16.0)
    assert f.uncertain and "4096" in f.detail and "SIN CERTEZA" in f.detail


def test_more_context_needs_more_memory_and_q8_cache_needs_less():
    a, b = d.fits(7.6, 12, 4096, 16).need_gb, d.fits(7.6, 12, 32768, 16).need_gb
    assert b > a
    assert d.fits(7.6, 12, 32768, 16, "q8_0").need_gb < b


def test_quant_and_hybrid_warnings():
    assert any("Q4_K_M" in w for w in d.model_warnings("mistral-nemo:12b", "Q4_K_M"))
    assert not d.model_warnings("qwen3:8b", "Q4_K_M")
    assert any("híbrida" in w for w in d.model_warnings("granite4:3b", None))


def test_recommendation_comes_from_autotest_not_from_a_list():
    c = [{"model": "a", "size_gb": 5, "fail_rate": 0.3}, {"model": "b", "size_gb": 4, "fail_rate": 0.1}, {"model": "c", "size_gb": 6, "fail_rate": 0.1},
         {"model": "d", "size_gb": 4, "fail_rate": None}, {"model": "e", "size_gb": 30, "fail_rate": 0.0}]
    assert d.recommend_from_autotest(c, 12)["model"] == "c"                  # empate de fallo → el mayor; 'e' no cabe; 'a' supera el umbral
    assert d.recommend_from_autotest([{"model": "x", "size_gb": 2, "fail_rate": None}], 12) is None


def test_conservative_profile():
    p = d.conservative_profile(cuda(16))
    assert p["env"]["OLLAMA_FLASH_ATTENTION"] == "1" and p["env"]["OLLAMA_NUM_PARALLEL"] == "1"
    assert p["kv_cache_type"] == "f16" and p["kv_never_default"] == "q4_0" and p["speculative_decoding"] is False
    assert "OLLAMA_FLASH_ATTENTION" not in d.conservative_profile(hw())["env"]
    assert d.conservative_profile(hw(acceleration="metal"))["env"]["OLLAMA_FLASH_ATTENTION"] == "1"


def test_every_table_model_passes_the_license_guard():
    """La guardia de 0.5: ninguna fila usa familias prohibidas ni licencias NC."""
    bad = ("jina", "xlam", "embeddinggemma", "functiongemma")
    for r in d.load_table()["rows"]:
        assert not any(b in r["model"].lower() for b in bad)
        assert not any(x in r["license"].lower() for x in ("non-commercial", "cc by-nc", "agpl", "sspl", "busl"))


def test_license_warning_until_license_is_read():
    r = d.pick_default(16)
    assert r["license_checked"] is False and "NO leída" in r["license_warning"]


def test_context_warning_for_thinking_models():
    assert "contexto bajo" in d.context_warning("qwen3.6:27b", 16384)
    assert d.context_warning("qwen3.6:27b", 262144) == ""
    assert d.context_warning("gemma4:12b", 4096) == ""
