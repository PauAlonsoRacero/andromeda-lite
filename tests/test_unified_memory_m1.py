"""Lote M1 (Andromeda Lite 1.2): memoria unificada de Apple Silicon.

Cubre los 5 tests obligatorios del informe de depuración del 05/11 y las
piezas que los sostienen (presión, page-outs, aviso de sysmon, interfaz).
"""
from __future__ import annotations

from _i18n import i18n_text  # VIS-11: textos en frontend/src/i18n/<idioma>.js
import logging
import platform
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.linear_orchestrator import memory_budget_gb
from app.hardware import unified_memory as um
from app.hardware.policy import LEVEL_VRAM_ESTIMATE, SYSTEM_VRAM_OVERHEAD_GB, PolicyEngine
from app.models.schemas import HardwareInfo
from app.specialists.profiles import SpecialistProfile

ROOT = Path(__file__).resolve().parents[1]
GIB = 1024 ** 3


@pytest.fixture(autouse=True)
def _cfg_por_defecto():
    um.configure(None)
    yield
    um.configure(None)


# ── 1 y 2: swap vs presión ──────────────────────────────────────────────────
def test_1_swap_52_con_presion_normal_no_reduce_el_presupuesto():
    # Mac del informe: 44,0 GiB asumidos, swap «52,3 %» de un fichero de 2 GB.
    normal = um.pressure_factor(um.PRESSURE_NORMAL)
    assert memory_budget_gb(44.0, 48.0, 52.3, pressure_factor=normal) == memory_budget_gb(44.0, 48.0, None)
    assert memory_budget_gb(44.0, 48.0, 52.3, pressure_factor=normal) == 37.4


def test_2_presion_critica_reduce_el_presupuesto():
    crit = um.pressure_factor(um.PRESSURE_CRITICAL)
    aviso = um.pressure_factor(um.PRESSURE_WARN)
    base = memory_budget_gb(44.0, 48.0, None, pressure_factor=1.0)
    assert memory_budget_gb(44.0, 48.0, 0.0, pressure_factor=crit) < memory_budget_gb(44.0, 48.0, 0.0, pressure_factor=aviso) < base


def test_2b_page_outs_sostenidos_reducen_y_un_pico_aislado_no():
    mon = um.PageoutMonitor()
    t, sout = 0.0, 0
    mon.feed(sout, now=t)
    for _ in range(4):                      # 200 MB/s durante 4 muestras
        t += 1.0
        sout += 200 * 1024 ** 2
        mon.feed(sout, now=t)
    assert mon.sustained(50.0, 3)
    assert um.pressure_factor(um.PRESSURE_NORMAL, True) < 1.0
    # un pico aislado entre muestras tranquilas no cuenta
    mon2 = um.PageoutMonitor()
    mon2.feed(0, now=0.0)
    for i, delta in enumerate([0, 0, 500 * 1024 ** 2, 0, 0]):
        mon2.feed(delta + (mon2._last[1]), now=float(i + 1))
    assert not mon2.sustained(50.0, 3)


def test_2c_el_contador_acumulado_no_se_toma_como_tasa():
    mon = um.PageoutMonitor()
    mon.feed(979_926 * 16384, now=0.0)       # valor acumulado del informe: la primera muestra no es tasa
    assert mon.last_rate() == 0.0
    mon.feed(979_926 * 16384, now=2.0)
    assert mon.last_rate() == 0.0


def test_2d_sin_fichero_yaml_se_usan_los_valores_de_seguridad():
    um.configure({"gpu_fraction": 0.5, "pressure_factor": {"critica": 0.4}})
    assert um.gpu_budget_gb(48.0) == 24.0
    assert um.pressure_factor("critica") == 0.4 and um.pressure_factor("aviso") == 0.8


def test_2e_el_yaml_trae_la_seccion_unified_memory():
    import yaml
    data = yaml.safe_load((ROOT / "config/hardware_policies.yaml").read_text(encoding="utf-8"))
    sec = data["unified_memory"]
    assert set(sec["pressure_factor"]) == {"normal", "aviso", "critica"}
    assert sec["gpu_fraction"] == pytest.approx(0.779)
    PolicyEngine(str(ROOT / "config/hardware_policies.yaml"))
    assert um.cfg()["pageout_samples"] == sec["pageout_samples"]


def test_2f_override_de_entorno_manda_sobre_la_fraccion(monkeypatch):
    monkeypatch.setenv("ANDROMEDA_HOST_VRAM_GB", "30")
    assert um.gpu_budget_gb(48.0) == 30.0


# ── 3: LLM descargables ─────────────────────────────────────────────────────
_RESIDENTES = [{"nombre": "gemma3:27b", "en_vram_gb": 19.78}, {"nombre": "gemma3:4b", "en_vram_gb": 4.31}]
_DESCARGABLE_GIB = (19.78 + 4.31) * 1e9 / GIB          # los 24,1 GB del informe, en GiB


def _snap(**kw):
    base = dict(total_gb=48.0, available_gb=7.11, pressure="normal", pageouts_mb_s=0.0,
                pageouts_sustained=False, resident_llms=_RESIDENTES, target_model="qwen3:8b")
    base.update(kw)
    return um.build_snapshot(**base)


def test_3_free_after_evict_suma_los_llm_descargables():
    s = _snap()
    assert s["evictable_gb"] == pytest.approx(_DESCARGABLE_GIB, abs=0.01)
    assert s["free_after_evict_gb"] == pytest.approx(7.11 + _DESCARGABLE_GIB, abs=0.02)   # el caso «7,4 libres → 19,3»
    assert s["resident_llm_gb"] == pytest.approx(_DESCARGABLE_GIB, abs=0.01)


def test_3b_el_modelo_que_se_va_a_usar_no_cuenta_como_descargable():
    s = _snap(target_model="gemma3:4b")
    assert s["evictable_gb"] == pytest.approx(19.78 * 1e9 / GIB, abs=0.01)
    s2 = _snap(target_model="gemma3:4b:latest")        # nombre con sufijo
    assert s2["evictable_gb"] == s["evictable_gb"]


def test_3c_nunca_supera_el_techo_de_la_gpu():
    s = _snap(available_gb=40.0)
    assert s["free_after_evict_gb"] == s["gpu_budget_gb"] == pytest.approx(48.0 * 0.779, abs=0.01)


def test_3d_los_embeddings_no_entran_en_la_suma():
    # build_snapshot solo recibe LLM: el filtrado vive en single_model.loaded (embeddings aparte)
    s = _snap(resident_llms=[], target_model=None)
    assert s["evictable_gb"] == 0 and s["free_after_evict_gb"] == pytest.approx(7.11)


# ── 4: bajada escalonada y degraded ─────────────────────────────────────────
def _motor(vram_libre=12.7):
    motor = PolicyEngine(str(ROOT / "config/hardware_policies.yaml"))
    hw = HardwareInfo(os="Darwin", cpu_model="M4 Max", cpu_cores=16, ram_total_gb=48.0, ram_available_gb=20.0,
                      gpus=[], total_vram_gb=36.0, acceleration="metal", max_tier=3)
    esp = SpecialistProfile(id="generalist", name="G", model_name="gemma3:4b", domain="x", description="x",
                            active=True, vram_required_gb=3.0, min_tier=1, system_prompt="x")
    return motor, hw, esp


def test_4_si_el_nivel_previsto_no_cabe_baja_a_mid_no_a_low():
    motor, _, esp = _motor()
    sel, total, niveles = motor._fit_specialists_to_vram(
        [esp], 1, 12.7 - SYSTEM_VRAM_OVERHEAD_GB, None, 3, {"generalist": "high"})
    assert sel and niveles["generalist"].startswith("mid")
    assert total == LEVEL_VRAM_ESTIMATE["mid"]


def test_4b_si_ni_mid_cabe_baja_a_low():
    motor, _, esp = _motor()
    sel, total, niveles = motor._fit_specialists_to_vram([esp], 1, 5.0, None, 3, {"generalist": "high"})
    assert niveles["generalist"].startswith("low") and total == LEVEL_VRAM_ESTIMATE["low"]


def test_4c_con_memoria_unificada_el_nivel_mid_que_cabe_no_marca_degraded():
    motor, hw, esp = _motor()
    mem = _snap(available_gb=12.7, resident_llms=[], target_model=None)
    pol = motor.derive_runtime_policy(hw, SimpleNamespace(specialist_levels={"generalist": "high"}), [esp],
                                      registry=None, memory=mem)
    assert pol.degraded is False
    assert pol.vram_free_gb == pytest.approx(12.7)


def test_4d_la_politica_usa_la_memoria_tras_descargar_no_la_libre_de_ahora(monkeypatch):
    motor, hw, esp = _motor()
    monkeypatch.setattr(motor._detector, "get_current_vram_free", lambda: 7.4)    # lo que veía antes
    mem = _snap()                                                                  # tras descargar: ~29 GiB
    pol = motor.derive_runtime_policy(hw, SimpleNamespace(), [esp], registry=None, memory=mem)
    assert pol.vram_free_gb == pytest.approx(mem["free_after_evict_gb"])
    assert pol.degraded is False                       # 7,4 < umbral 10 marcaba degradación falsa


def test_4e_degraded_solo_si_el_modelo_realmente_no_cabe(caplog):
    motor, hw, esp = _motor()
    mem = _snap(available_gb=SYSTEM_VRAM_OVERHEAD_GB + 1.0, resident_llms=[], target_model=None)
    with caplog.at_level(logging.WARNING):
        pol = motor.derive_runtime_policy(hw, SimpleNamespace(), [esp], registry=None, memory=mem)
    assert pol.degraded is True and pol.effective_specialists == ["generalist"]


def test_4f_presion_critica_con_poco_margen_marca_degraded():
    motor, hw, esp = _motor()
    # cabe justo (mid = 8 GB) sin presión; con presión crítica (×0,6) deja de caber
    libre = LEVEL_VRAM_ESTIMATE["mid"] + SYSTEM_VRAM_OVERHEAD_GB + 0.5
    ok = motor.derive_runtime_policy(hw, SimpleNamespace(), [esp], registry=None,
                                     memory=_snap(available_gb=libre, resident_llms=[], target_model=None))
    mal = motor.derive_runtime_policy(hw, SimpleNamespace(), [esp], registry=None,
                                      memory=_snap(available_gb=libre, resident_llms=[], target_model=None,
                                                   pressure="critica"))
    assert ok.degraded is False and mal.degraded is True


# ── 5: Windows y Linux sin cambios ──────────────────────────────────────────
def test_5_fuera_de_mac_no_hay_snapshot_y_el_swap_sigue_contando(monkeypatch):
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    assert um.is_active() is False and um.snapshot() is None and um.free_now_gb() is None
    assert memory_budget_gb(44.0, 48.0, 52.3) == 22.4            # comportamiento anterior intacto
    assert memory_budget_gb(0.0, 32.0, None) == round(32 * 0.6 * 0.85, 1)


def test_5b_sysmon_en_linux_sigue_avisando_del_swap():
    from app.core import sysmon as sm
    s = {"swap": {"total_gb": 8, "used_pct": 70}, "mem": {"used_pct": 10}, "gpus": [], "cpu": {"total_pct": 5}}
    assert "swap_high" in {a["code"] for a in sm.alerts(s)}


# ── sysmon e interfaz en macOS ──────────────────────────────────────────────
def _s_mac(presion):
    return {"swap": {"total_gb": 2, "used_pct": 52.3}, "mem": {"used_pct": 40}, "gpus": [], "cpu": {"total_pct": 5},
            "unified_memory": True, "memory_pressure": presion}


def test_6_en_mac_el_swap_al_52_no_avisa_y_la_presion_si():
    from app.core import sysmon as sm
    assert sm.alerts(_s_mac("normal")) == []
    assert {a["code"] for a in sm.alerts(_s_mac("aviso"))} == {"memory_pressure_warn"}
    crit = sm.alerts(_s_mac("critica"))
    assert [a["code"] for a in crit] == ["memory_pressure_critical"] and crit[0]["severity"] == "warn"


def test_6b_textos_de_presion_en_los_6_idiomas():
    src = i18n_text()
    for clave in ("sm.alert_memory_pressure_warn", "sm.alert_memory_pressure_critical"):
        assert len(re.findall(re.escape(f"'{clave}'"), src)) == 6, clave


def test_7_el_chat_usa_la_memoria_unificada_y_no_el_swap_en_mac():
    src = (ROOT / "backend/app/routes/chat.py").read_text(encoding="utf-8")
    assert "unified_memory" in src and "pressure_factor=" in src
    assert "memory=" in src          # se pasa la instantánea a derive_runtime_policy


def test_8_detector_en_mac_no_usa_el_09_ni_el_tope_fijo(monkeypatch):
    from app.hardware import detector as det
    monkeypatch.delenv("ANDROMEDA_HOST_VRAM_GB", raising=False)
    monkeypatch.setattr(um, "free_now_gb", lambda: 21.3)
    monkeypatch.setattr(det.sys, "platform", "darwin")
    assert det.HardwareDetector().get_current_vram_free() == 21.3


# ── snapshot_async: ejecuta de verdad la ruta que usa el chat ───────────────
import asyncio


def test_9_snapshot_async_lee_los_llm_residentes_y_los_cuenta_como_descargables(monkeypatch):
    from app.inference import single_model
    monkeypatch.setattr(um, "is_active", lambda: True)
    monkeypatch.setattr(um, "pressure_level", lambda **kw: "normal")
    monkeypatch.setattr(single_model, "enabled", lambda: True)

    async def loaded(base):
        assert base == "http://x:11434"
        return {"llms": _RESIDENTES, "embeddings": [{"nombre": "nomic-embed-text", "en_vram_gb": 0.5}]}
    monkeypatch.setattr(single_model, "loaded", loaded)
    fake_vm = SimpleNamespace(total=48 * GIB, available=int(7.11 * GIB))
    import psutil
    monkeypatch.setattr(psutil, "virtual_memory", lambda: fake_vm)
    snap = asyncio.run(um.snapshot_async("http://x:11434"))
    assert snap["evictable_gb"] == pytest.approx(_DESCARGABLE_GIB, abs=0.01)      # el embedding no cuenta
    assert snap["free_after_evict_gb"] == pytest.approx(7.11 + _DESCARGABLE_GIB, abs=0.05)
    assert snap["pressure"] == "normal" and snap["budget_factor"] == 1.0


def test_9b_snapshot_async_fuera_de_mac_es_none(monkeypatch):
    monkeypatch.setattr(um, "is_active", lambda: False)
    assert asyncio.run(um.snapshot_async("http://x:11434")) is None


def test_9c_pressure_level_lee_el_nivel_del_sistema(monkeypatch):
    monkeypatch.setattr(um, "_read_sysctl_pressure", lambda: 4)
    assert um.pressure_level(use_cache=False) == "critica"
    monkeypatch.setattr(um, "_read_sysctl_pressure", lambda: 2)
    assert um.pressure_level(use_cache=False) == "aviso"
    monkeypatch.setattr(um, "_read_sysctl_pressure", lambda: None)       # sin dato no se castiga
    assert um.pressure_level(use_cache=False) == "normal"
