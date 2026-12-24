"""Lote M3a (Andromeda Lite 1.2): memoria medida por modelo, no escrita en el código."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import memory_profile as mp
from app.core.linear_orchestrator import fit_level_to_memory, memory_budget_gb

ROOT = Path(__file__).resolve().parents[1]
GIB = 1024 ** 3


@pytest.fixture(autouse=True)
def _limpio():
    mp.reset()
    mp.configure(None)
    yield
    mp.reset()
    mp.configure(None)


def _medir(nombre, gb_decimales, digest="d1", ctx=16384):
    mp.observe(nombre, digest, ctx, gb_decimales * 1e9)


# ── 1: con el mismo presupuesto, la huella real decide qué cabe ─────────────
def test_1_8b_27b_y_32b_con_el_mismo_presupuesto():
    _medir("qwen3:8b", 5.94)
    _medir("gemma3:27b", 19.78)
    _medir("qwen2.5:32b", 25.0)
    estimar = lambda m: mp.estimate_gib(m, lambda x: 99.0)            # sin medida valdría 99: se ve si se usa
    por_nivel = {"ultra": "qwen2.5:32b", "high": "gemma3:27b", "mid": "qwen3:8b"}
    assert fit_level_to_memory("ultra", por_nivel, 30.0, estimar) == "ultra"      # 25 GB (23,3 GiB) caben en 30
    assert fit_level_to_memory("ultra", por_nivel, 21.0, estimar) == "high"       # el 32B no cabe, el 27B sí
    assert fit_level_to_memory("ultra", por_nivel, 8.0, estimar) == "mid"         # solo cabe el 8B


# ── 2: la medida sustituye a la estimación ──────────────────────────────────
def test_2_gemma3_4b_estimado_3_4_pasa_a_lo_medido():
    estimado = lambda m: 3.4
    assert mp.estimate_gib("gemma3:4b", estimado) == 3.4              # aún sin medir
    _medir("gemma3:4b", 4.31)
    medido = mp.estimate_gib("gemma3:4b", estimado)
    assert medido == round(4.31e9 / GIB, 2) and medido > 3.4 * 0.0 + 3.9


# ── 3: cambiar digest, contexto o versión de Ollama invalida el perfil ──────
def test_3_el_digest_distinto_invalida():
    _medir("qwen3:8b", 5.94, digest="aaa")
    assert mp.measured_gib("qwen3:8b", digest="aaa") is not None
    assert mp.measured_gib("qwen3:8b", digest="bbb") is None          # el modelo cambió: se vuelve a medir
    _medir("qwen3:8b", 6.5, digest="bbb")                              # al volver a cargarlo se re-mide
    assert mp.measured_gib("qwen3:8b", digest="bbb") == round(6.5e9 / GIB, 2)


def test_3b_la_version_de_ollama_distinta_invalida():
    mp.set_ollama_version("0.13.3")
    _medir("qwen3:8b", 5.94)
    assert mp.measured_gib("qwen3:8b") is not None
    mp.set_ollama_version("0.14.0")
    assert mp.measured_gib("qwen3:8b") is None


def test_3c_el_contexto_distinto_invalida():
    _medir("qwen3:8b", 5.94, ctx=16384)
    assert mp.measured_gib("qwen3:8b", ctx=16384) is not None
    assert mp.measured_gib("qwen3:8b", ctx=32768) is None


def test_3d_se_guarda_y_se_recupera_del_disco(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANDROMEDA_ENVIRONMENT", "produccion")
    mp.reset()
    _medir("qwen3:8b", 5.94)
    assert (tmp_path / "model_footprints.json").exists()      # B2: ya no comparte nombre con el perfil del usuario
    mp.reset()                                                         # «reinicio» de la app
    assert mp.measured_gib("qwen3:8b") == round(5.94e9 / GIB, 2)


def test_3e_sin_datos_validos_no_inventa():
    mp.observe("x", "d", 1, 0)
    mp.observe("", "d", 1, 1e9)
    assert mp.measured_gib("x") is None


# ── la huella se aprende sola de /api/ps ────────────────────────────────────
def test_4_single_model_loaded_aprende_la_huella(monkeypatch):
    from app.inference import ollama_http, single_model

    class _C:
        async def get(self, url, timeout=None):
            return SimpleNamespace(status_code=200, json=lambda: {"models": [
                {"name": "gemma3:4b", "digest": "abc", "size": 4_310_000_000, "size_vram": 4_310_000_000, "context_length": 16384},
                {"name": "nomic-embed-text:latest", "digest": "e", "size": 600_000_000, "size_vram": 600_000_000}]})

    class _S:
        async def __aenter__(self):
            return _C()

        async def __aexit__(self, *a):
            return False
    monkeypatch.setattr(ollama_http, "session", lambda: _S())
    asyncio.run(single_model.loaded("http://x:11434"))
    assert mp.measured_gib("gemma3:4b", digest="abc", ctx=16384) == round(4.31e9 / GIB, 2)
    assert mp.measured_gib("nomic-embed-text:latest") is None          # los embeddings no se perfilan


# ── 5: constantes fuera del código ──────────────────────────────────────────
def test_5_la_holgura_viene_del_yaml_y_cambia_el_presupuesto():
    import yaml
    sec = yaml.safe_load((ROOT / "config/hardware_policies.yaml").read_text(encoding="utf-8"))["memory_budget"]
    assert set(sec) == {"headroom_fraction", "cpu_only_ram_fraction", "swap_alert_percent", "swap_factor"}
    assert memory_budget_gb(44.0, 48.0, None) == 37.4
    mp.configure({"headroom_fraction": 0.5})
    assert memory_budget_gb(44.0, 48.0, None) == 22.0


def test_5b_sin_literales_de_memoria_ni_unidades_fuera_del_modulo_de_unidades():
    app = ROOT / "backend/app"
    prohibido = re.compile(r"1024\s*\*\*\s*3|1000\s*\*\*\s*3|\b1e9\b|1_000_000_000")
    for rel in ("hardware/unified_memory.py", "core/linear_orchestrator.py", "core/memory_profile.py"):
        for n, ln in enumerate((app / rel).read_text(encoding="utf-8").splitlines(), 1):
            if prohibido.search(ln.split("#")[0]) and not (rel.endswith("memory_profile.py") and ln.startswith("BYTES_")):
                pytest.fail(f"{rel}:{n} unidad escrita a mano: {ln.strip()}")
    orq = (app / "core/linear_orchestrator.py").read_text(encoding="utf-8")
    cuerpo = orq[orq.index("def memory_budget_gb"):orq.index("def fit_level_to_memory")]
    assert not re.search(r"\b0\.85\b|\*\s*0\.6\b|>\s*50\b", cuerpo)


def test_6_el_chat_estima_con_la_huella_aprendida():
    src = (ROOT / "backend/app/routes/chat.py").read_text(encoding="utf-8")
    assert "_mprof.estimate_gib" in src
