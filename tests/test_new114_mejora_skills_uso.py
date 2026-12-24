"""NEW-114 — Mejora de skills con el uso (sobre NEW-20 reparación, NEW-26 ciclo a prueba y NEW-112 gate).

ACEPTAR: un parche malformado se revierte solo; un parche que empeora evals no se activa; tras un timeout no se aplica dos veces;
el usuario puede fijar (pin) una skill para que no se toque. Además: telemetría local sin contenido sensible, propuesta solo con
patrón repetido, sin cambios silenciosos en skills que conceden herramientas, destilación como job de la cola existente (o
recordatorio). Simulado: trazas a mano y SimModel (no mide un modelo).
"""
import time

import pytest

from app.skills import drafts, usage
from app.skills.from_runs import runs_from_events
from app.skills.loader import SkillRegistry
from app.skills.trial import LearningStore, LearnError, skill_text
from app.skills.usage import UsageStore

from test_new01_skills_desde_ejecuciones import run
from test_new20_reparar_skills import BODY, NOFILE

TOOLS = drafts.known_tool_names()
SID = "informe-ventas"
SECRETO = "ghp_" + "Z9y8X7w6V5u4T3s2R1q0P9o8N7m6L5k4J3i2"


@pytest.fixture
def base(tmp_path):
    (tmp_path / "f").mkdir()
    reg = SkillRegistry(tmp_path / "f", tmp_path / "u")
    reg.save_user_skill(SID, SID, "Prepara el informe mensual de ventas", BODY)
    st = LearningStore(tmp_path / "skill_learning.json")
    return reg, st, UsageStore.beside(st.path)


def _runs(fallos=2, buenos=1, err=NOFILE, sid=SID):
    ts = time.time() + 10
    evs = []
    for i in range(buenos):
        evs += run(f"{sid}-ok{i}", [("read_file", "datos/a.csv"), ("create_document", "i.docx")], ts=ts + i, skill=sid)
    for i in range(fallos):
        evs += run(f"{sid}-ko{i}", [], ts=ts + 100 + i, skill=sid, fail=("read_file", err), final="done")
    return runs_from_events(evs)


def _propuesta(base, fallos=2):
    reg, st, us = base
    res = usage.distill(reg, us, st, _runs(fallos), known_tools=TOOLS)
    return res


# ── telemetría y patrón repetido ────────────────────────────────────────────────────────────────────────────────
def test_telemetria_local_sin_contenido_sensible_e_idempotente(base):
    reg, st, us = base
    runs = _runs(2, err=f"FileNotFoundError: /Users/pau/privado/clientes.csv token={SECRETO}")
    assert us.ingest(runs) == 3 and us.ingest(runs) == 0                     # las mismas trazas no cuentan dos veces
    us.feedback(SID, ok=False, rating=2)
    e = us.get(SID)
    assert (e["activations"], e["ok"], e["fail"], e["corrections"], e["rating_sum"], e["rating_n"]) == (3, 1, 2, 1, 2, 1)
    assert e["tool_failures"] == {"read_file": {"missing_input": 2}}
    raw = us.path.read_text(encoding="utf-8")
    for sensible in (SECRETO, "/Users/pau", "clientes", "datos/a.csv", "i.docx", "Prepara"):
        assert sensible not in raw


def test_propuesta_de_parche_solo_con_patron_repetido(base):
    reg, st, us = base
    assert _propuesta(base, fallos=1)["proposals"] == [] and us.patterns(SID) == []
    res = _propuesta(base, fallos=2)
    assert len(res["proposals"]) == 1 and res["proposals"][0]["source"] == "distill" and res["proposals"][0]["kind"] == "repair"
    assert usage.distill(reg, us, st, _runs(2), known_tools=TOOLS)["skipped"] == [{"skill_id": SID, "reason": "already_proposed"}]
    assert "Precaución" not in reg.get(SID).body                             # proponer ≠ aplicar


def test_correcciones_repetidas_proponen_parche(base):
    reg, st, us = base
    us.feedback(SID, ok=False)
    assert usage.distill(reg, us, st, [], known_tools=TOOLS)["proposals"] == []
    us.feedback(SID, ok=False)
    p = usage.distill(reg, us, st, [], known_tools=TOOLS)["proposals"][0]
    assert "corregido por la persona 2 veces" in p["payload"]["body"] and p["evaluation"]["passed"], p["evaluation"]


# ── ACEPTAR ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_parche_malformado_se_revierte_solo(base):
    reg, st, us = base
    e = _propuesta(base)["proposals"][0]
    antes = skill_text(reg, SID)
    roto = e["payload"]["body"] + "\nDetalle en [la guía](references/no-existe.md).\n"
    with pytest.raises(LearnError) as ei:
        st.approve(e["id"], reg, approved=True, known_tools=TOOLS, edits={"body": roto})
    assert ei.value.key == "err.learn_quality" and any("mal formada" in x for x in ei.value.detail)
    assert skill_text(reg, SID) == antes and st.get(e["id"])["status"] == "rolled_back"
    assert any("no-existe" in (reg.user_skills_dir.parent / "skill_history" / SID / f"{h['version']}.md").read_text()
               for h in reg.history(SID))                                   # la versión mala queda en el historial, no activa


def test_parche_que_empeora_evals_no_se_activa(base):
    from eval import skills_gate as g
    reg, st, us = base
    e = _propuesta(base)["proposals"][0]
    antes = skill_text(reg, SID)
    cal = {"evals": [{"id": "q1", "prompt": "Prepara el informe", "expected_output": "OK", "assertions": [{"type": "contains", "value": "OK"}]}]}
    act_ok = {"train": {"ok": True, "accuracy": 1.0}, "validation": {"ok": True, "accuracy": 1.0}}
    sim = g.SimModel(lambda msgs, seed: "OK" if msgs[0]["role"] == "system" and "Precaución" not in msgs[0]["content"] else "nada")

    def gate(reg_, sid, previous_body):
        return g.gate(act_ok, g.quality_suite(reg_.get(sid).body, cal, sim, previous_body=previous_body))

    with pytest.raises(LearnError) as ei:
        st.approve(e["id"], reg, approved=True, known_tools=TOOLS, gate=gate)
    assert any("el parche baja de 1.0 (versión previa) a 0.0" in x for x in ei.value.detail), ei.value.detail
    assert skill_text(reg, SID) == antes and st.get(e["id"])["status"] == "rolled_back"
    assert not [t for t in st.view()["trials"] if t["skill_id"] == SID]


def test_tras_timeout_no_se_aplica_dos_veces(base, monkeypatch):
    reg, st, us = base
    e = _propuesta(base)["proposals"][0]
    t = st.approve(e["id"], reg, approved=True, known_tools=TOOLS, op_id="op-1")
    n = len(reg.history(SID))
    again = st.approve(e["id"], reg, approved=True, known_tools=TOOLS, op_id="op-1")   # el cliente no vio la respuesta
    assert again["replayed"] is True and again["skill_id"] == SID and len(reg.history(SID)) == n and t["status"] == "trial"
    # corte DESPUÉS de escribir y antes de registrar: reintentar reconcilia sin escribir otra versión
    reg.save_user_skill("otra", "otra", "Prepara el informe mensual de compras", BODY)
    us.ingest(_runs(2, sid="otra"))
    e2 = usage.distill(reg, us, st, _runs(2, sid="otra"), known_tools=TOOLS)["proposals"][0]
    orig = reg.save_user_skill

    def corta(*a, **kw):
        orig(*a, **kw)
        raise TimeoutError("plazo agotado")

    monkeypatch.setattr(reg, "save_user_skill", corta)
    with pytest.raises(TimeoutError):
        st.approve(e2["id"], reg, approved=True, known_tools=TOOLS, op_id="op-2")
    monkeypatch.setattr(reg, "save_user_skill", orig)
    n2 = len(reg.history("otra"))
    t2 = st.approve(e2["id"], reg, approved=True, known_tools=TOOLS, op_id="op-2")
    assert t2["status"] == "trial" and len(reg.history("otra")) == n2 and "Precaución" in reg.get("otra").body
    assert st.get(e2["id"])["status"] == "approved"


def test_pin_impide_que_se_toque(base):
    reg, st, us = base
    e = _propuesta(base)["proposals"][0]
    us.pin(SID, True)
    assert usage.distill(reg, us, st, _runs(3), known_tools=TOOLS)["skipped"] == [{"skill_id": SID, "reason": "pinned"}]
    with pytest.raises(LearnError) as ei:
        st.approve(e["id"], reg, approved=True, known_tools=TOOLS)
    assert ei.value.key == "err.learn_state" and "Precaución" not in reg.get(SID).body
    us.pin(SID, False)
    t = st.approve(e["id"], reg, approved=True, known_tools=TOOLS)
    us.pin(SID, True)
    evs = []
    for i in range(3):
        evs += run(f"m{i}", [], ts=t["started"] + 5 + i, skill=SID, fail=("read_file", "boom"), final="error")
    assert st.sweep(reg, evs) == [] and "Precaución" in reg.get(SID).body   # fijada: no se retira sola


def test_skill_que_concede_herramientas_no_cambia_sin_revision_explicita(base):
    reg, st, us = base
    d = reg.user_skills_dir / "con-permisos"
    d.mkdir()
    (d / "SKILL.md").write_text("---\nname: con-permisos\ndescription: Prepara el informe mensual con lectura\nallowed-tools: read_file\n---\n"
                                + BODY, encoding="utf-8")
    reg.reload()
    e = usage.distill(reg, us, st, _runs(2, sid="con-permisos"), known_tools=TOOLS)["proposals"][0]
    with pytest.raises(LearnError) as ei:
        st.approve(e["id"], reg, approved=True, known_tools=TOOLS)
    assert ei.value.key == "err.learn_capability" and any("concede herramientas" in x for x in ei.value.detail)
    assert st.approve(e["id"], reg, approved=True, known_tools=TOOLS, capability_ack=True)["status"] == "trial"


# ── HTTP ────────────────────────────────────────────────────────────────────────────────────────────────────────
from test_new01_skills_desde_ejecuciones import cliente  # noqa: E402,F401,F811


def test_rutas_http_telemetria_pin_y_destilacion(cliente):  # noqa: F811
    cl = cliente
    reg = cl.app.state.skill_registry
    reg.save_user_skill(SID, SID, "Prepara el informe mensual de ventas", BODY)
    assert cl.post("/api/skill-learning/usage/nope/pin", json={"pinned": True}).status_code == 404
    assert cl.post(f"/api/skill-learning/usage/{SID}/feedback", json={"ok": False, "rating": 9}).json()["usage"]["corrections"] == 1
    r = cl.post(f"/api/skill-learning/usage/{SID}/feedback", json={"ok": False, "rating": 4})
    assert r.status_code == 200 and r.json()["usage"]["rating_n"] == 1
    assert cl.post(f"/api/skill-learning/usage/{SID}/pin", json={"pinned": True}).json()["pins"] == [SID]
    assert cl.post("/api/skill-learning/distill", json={}).json()["error_key"] == "err.learn_consent"
    from app.core.resource_budget import BUDGET
    with BUDGET.interactive():                                               # algo interactivo en curso: no hay job, recordatorio
        r = cl.post("/api/skill-learning/distill", json={"consent": True}).json()
    assert r == {"started": False, "reminder": True, "reason": "interactivo_en_curso"}
    r = cl.post("/api/skill-learning/distill", json={"consent": True})
    assert r.status_code == 200 and r.json()["started"] is True
    for _ in range(100):
        v = cl.get("/api/skill-learning/usage").json()
        if v["distill"].get("state") != "running":
            break
        time.sleep(0.05)
    assert v["distill"]["state"] == "done" and v["distill"]["skipped"] == [{"skill_id": SID, "reason": "pinned"}]
    assert v["pins"] == [SID] and v["skills"][SID]["corrections"] == 2 and BUDGET.active().get("skills_distill") is None
    cl.post(f"/api/skill-learning/usage/{SID}/pin", json={"pinned": False})
    cl.post("/api/skill-learning/distill", json={"consent": True})
    for _ in range(100):
        v = cl.get("/api/skill-learning/usage").json()
        if v["distill"].get("state") != "running":
            break
        time.sleep(0.05)
    pid = v["distill"]["proposals"][0]
    r = cl.post(f"/api/skill-learning/proposals/{pid}/approve", json={"approved": True, "op_id": "x1"})
    assert r.status_code == 200 and r.json()["trial"]["status"] == "trial"
    r = cl.post(f"/api/skill-learning/proposals/{pid}/approve", json={"approved": True, "op_id": "x1"})
    assert r.status_code == 200 and r.json()["trial"]["replayed"] is True
