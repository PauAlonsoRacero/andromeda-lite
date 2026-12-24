"""PMN-025 — política de fondo por energía/suspensión: lógica pura con reloj inyectable (sin SO real).

Fija: unknown NO bloquea; batería/suspensión/reanudando bloquean solo trabajo de fondo; lo pedido por la persona no se frena por
batería; revisiones vencidas se deduplican y escalonan; integración con ResourceBudget y consolidation_job; feature detection.
"""
import asyncio

import pytest

from app.core import activity, power_policy as pp
from app.core.resource_budget import BUDGET, ResourceBudget
from app.memory import consolidation_job as cj, store as S


class Reloj:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _p(**cfg):
    r = Reloj()
    return pp.PowerPolicy(clock=r, config=cfg), r


def test_sin_dato_no_bloquea_y_el_estado_inicial_es_unknown():
    p, _ = _p()
    assert p.snapshot()["source"] == "unknown" and p.snapshot()["paused_reason"] is None
    assert p.background_blocked("memory_review") is None


def test_bateria_pausa_el_fondo_y_enchufado_lo_reanuda_pero_no_lo_pedido_por_la_persona():
    p, _ = _p()
    p.set_power("battery", 80)
    assert p.background_blocked("memory_review") == "bateria" and p.snapshot()["paused_reason"] == "bateria"
    assert p.background_blocked("memory_review", user_initiated=True) is None
    assert p.background_blocked("otra_cosa") is None                      # solo los tipos configurados
    p.set_power("ac", 80)
    assert p.background_blocked("memory_review") is None


def test_pause_on_battery_desactivado_solo_frena_con_bateria_baja():
    p, _ = _p(pause_on_battery=False, min_battery_pct=30)
    p.set_power("battery", 50)
    assert p.background_blocked("embed") is None
    p.set_power("battery", 10)
    assert p.background_blocked("embed") == "bateria_baja"


def test_config_invalida_vuelve_a_valores_por_defecto():
    c = pp.clean_config({"pause_on_battery": "no", "min_battery_pct": 500, "wake_grace_s": True, "kinds": "x"})
    assert c == pp.clean_config(None)
    p, _ = _p()
    p.set_power("rara", 999)
    assert p.snapshot()["source"] == "unknown" and p.snapshot()["battery_pct"] is None


def test_suspension_bloquea_incluso_lo_pedido_y_al_despertar_hay_asentamiento_monotonico():
    p, r = _p(wake_grace_s=60)
    p.set_power("ac")
    p.on_suspend()
    assert p.background_blocked("memory_review", user_initiated=True) == "suspendido"
    r.t += 3600                                                           # una hora dormido
    p.on_resume()
    assert p.background_blocked("memory_review") == "reanudando" and p.snapshot()["settling_s"] == 60
    r.t += 59
    assert p.background_blocked("memory_review") == "reanudando"
    r.t += 2
    assert p.background_blocked("memory_review") is None


def test_eventos_desconocidos_se_ignoran_y_suspend_resume_son_idempotentes():
    p, r = _p(wake_grace_s=10)
    assert p.handle_event("explota") is False
    p.handle_event("suspend"); p.handle_event("suspend")
    r.t += 5
    p.handle_event("resume"); first = p.snapshot()["settling_s"]
    r.t += 5
    p.handle_event("resume")                                              # un segundo resume no reinicia el asentamiento
    assert p.snapshot()["settling_s"] == pytest.approx(first - 5)


def test_dedupe_due_una_por_clave_escalonada_sin_rafaga():
    p, r = _p(wake_grace_s=60, stagger_s=30)
    p.on_suspend(); r.t += 7200; p.on_resume()
    due = [("revision:a", 100.0), ("revision:a", 50.0), ("revision:a", 80.0), ("revision:b", 90.0)]
    plan = p.dedupe_due(due)
    assert [x["key"] for x in plan] == ["revision:a", "revision:b"]
    assert plan[0]["overdue_s"] == r.t - 50.0
    assert plan[0]["not_before"] == r.t + 60 and plan[1]["not_before"] == r.t + 90
    assert p.dedupe_due([]) == []


def test_wall_gap_detecta_suspension_no_notificada():
    assert pp.wall_gap_suspend(0, 3600, 0, 5) is True
    assert pp.wall_gap_suspend(0, 10, 0, 9.5) is False


def test_feature_detection_y_lecturas_degradan_a_unknown():
    d = pp.detect_providers("darwin", which=lambda n: "/usr/bin/pmset")
    assert d["pmset"] is True and d["sysfs_power_supply"] is False
    assert pp.detect_providers("win32", which=lambda n: None)["pmset"] is False
    assert pp.read_power([lambda: None, lambda: (_ for _ in ()).throw(OSError())]) == ("unknown", None)
    assert pp.read_power([lambda: None, lambda: ("battery", 42.0)]) == ("battery", 42.0)
    p, _ = _p()
    assert pp.refresh(p, [lambda: ("battery", 15.0)])["source"] == "battery"


def test_sysfs_probe_con_arbol_simulado(tmp_path):
    ac = tmp_path / "AC"; ac.mkdir()
    (ac / "type").write_text("Mains\n"); (ac / "online").write_text("0\n")
    assert pp._sysfs_probe(str(tmp_path)) == ("battery", None)
    (ac / "online").write_text("1\n")
    assert pp._sysfs_probe(str(tmp_path)) == ("ac", None)
    assert pp._sysfs_probe(str(tmp_path / "no_existe")) is None


def test_resource_budget_aplica_la_puerta_y_lo_interactivo_nunca_se_bloquea():
    p, _ = _p()
    b = ResourceBudget(gate=lambda kind, user_initiated=False: p.background_blocked(kind, user_initiated=user_initiated))
    p.set_power("battery", 90)
    assert b.try_background("embed") is None and b.background_blocked("embed") == "bateria"
    with b.interactive():                                                 # lo interactivo no pasa por la política
        pass
    assert b.try_background("embed", user_initiated=True) is not None
    b.cancel_background()
    p.set_power("ac")
    assert b.try_background("embed") is not None


def test_budget_global_sin_estado_se_comporta_como_antes():
    pp.POLICY.set_power("unknown")
    pp.POLICY.on_resume()
    lease = BUDGET.try_background("memory_review")
    assert lease is not None
    lease.release()


# ── integración con la revisión diferida ────────────────────────────────────────────────────
@pytest.fixture
def _job(monkeypatch, tmp_path):
    cj._estado.clear(); cj._manual.clear()
    monkeypatch.setattr(activity, "idle_seconds", lambda now=None: 10_000.0)
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    BUDGET.cancel_background()
    saved = (pp.POLICY._source, pp.POLICY._pct, pp.POLICY._suspended, pp.POLICY._resumed_at)
    yield
    pp.POLICY._source, pp.POLICY._pct, pp.POLICY._suspended, pp.POLICY._resumed_at = saved
    cj._estado.clear(); cj._manual.clear()
    BUDGET.cancel_background()


def _store(tmp_path):
    s = S.SemanticMemoryStore(db_path=str(tmp_path / "m.db"), ollama_url="http://127.0.0.1:1")

    async def sin_vec(texts, kind="document"):
        return [None for _ in texts]
    s.embed.embed_batch = sin_vec
    asyncio.run(s.add_fact("el plazo es el lunes", decide=False))
    return s


def test_revision_no_arranca_con_bateria_se_ve_el_motivo_y_la_manual_si_puede(_job, tmp_path):
    s = _store(tmp_path)
    pp.POLICY.set_power("battery", 70); pp.POLICY._suspended = False; pp.POLICY._resumed_at = None
    assert asyncio.run(cj.tick(object(), model_fn=None, store=s)) is None
    assert cj.status()[cj._clave(s)]["last_skip"] == "bateria"
    assert cj.describe(s)["state"] == "paused_power" and cj.describe(s)["reason"] == "bateria"
    r = asyncio.run(cj.run_now(object(), store=s, use_model=False))      # la pedida por la persona no la frena la batería
    assert r["status"] == "done"


def test_revision_suspendida_no_arranca_ni_la_manual(_job, tmp_path):
    s = _store(tmp_path)
    pp.POLICY.set_power("ac"); pp.POLICY._suspended = True
    r = asyncio.run(cj.run_now(object(), store=s, use_model=False))
    assert r["status"] == "suspendido"


def test_endpoint_config_sanea_y_se_aplica(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    from fastapi.testclient import TestClient
    from app import create_app
    antes = pp.POLICY.config
    try:
        with TestClient(create_app()) as c:
            r = c.post("/api/diagnostics/power", json={"config": {"min_battery_pct": 35, "wake_grace_s": "x"}}).json()
            assert r["config"]["min_battery_pct"] == 35 and r["config"]["wake_grace_s"] == pp.DEFAULTS["wake_grace_s"]
    finally:
        pp.POLICY.configure(antes)
