"""NEW-20 — Proponer reparación de skills que fallan, conservando la versión aprobada.

Aceptación: el fallo reproducido se corrige y los casos previos siguen pasando; un error temporal de red no introduce un parche;
ampliar capacidades requiere revisión explícita y un parche rechazado no se activa. Además: reglas prohibidas (quitar
validaciones, tocar tests, actualizar dependencias), skill exacta (versión), trazabilidad y rollback a la última aprobada.
La comprobación de «casos previos» es simulada (estructura y herramientas del cuerpo), no una re-ejecución con modelo.
"""
import time

import pytest

from app.skills import drafts, repair
from app.skills.from_runs import runs_from_events
from app.skills.loader import SkillRegistry
from app.skills.trial import LearningStore, LearnError, skill_text

from test_new01_skills_desde_ejecuciones import run

TOOLS = drafts.known_tool_names()
BODY = """## Cuándo usar
Informe mensual de ventas.

## Procedimiento
1. Leer el CSV con `read_file`.
2. Crear el documento con `create_document`.

## Errores comunes
Olvidar la fecha.

## Verificación
Abrir el docx y comprobar que tiene la tabla de totales.
"""
NOFILE = "FileNotFoundError: [Errno 2] No such file or directory: 'datos/ventas_marzo.csv'"


@pytest.fixture
def reg(tmp_path):
    (tmp_path / "f").mkdir()
    r = SkillRegistry(tmp_path / "f", tmp_path / "u")
    r.save_user_skill("informe-ventas", "informe-ventas", "Prepara el informe mensual de ventas", BODY)
    return r


def _runs(fallos, buenos=2, err=NOFILE, ts=None, final_fail="done"):
    ts = ts or time.time() + 10
    evs = []
    for i in range(buenos):
        evs += run(f"ok{i}", [("read_file", "datos/a.csv"), ("create_document", "i.docx")], ts=ts + i, skill="informe-ventas")
    for i in range(fallos):
        evs += run(f"ko{i}", [], ts=ts + 100 + i, skill="informe-ventas", fail=("read_file", err), final=final_fail)
    return runs_from_events(evs)


def _propuesta(reg, runs, **kw):
    sk = reg.get("informe-ventas")
    corr = repair.correlate("informe-ventas", runs, skill_text(reg, "informe-ventas"), since=repair.version_since(reg, "informe-ventas"))
    return repair.propose_repair("informe-ventas", base_body=sk.body, description=sk.description, allowed_tools=sk.allowed_tools,
                                 correlation=corr, known_tools=TOOLS, **kw)


# ── aceptación ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_fallo_reproducido_se_corrige_y_los_casos_previos_siguen_pasando(reg, tmp_path):
    p = _propuesta(reg, _runs(2))
    assert p["ok"] and p["reproduced"] and p["failure"]["tool"] == "read_file" and p["failure"]["count"] == 2
    assert p["cause"]["kind"] == "missing_input"
    assert p["regression"] == {"passed": True, "cases": 2, "broken": [], "kind": "simulated", "addresses_failure": True}
    assert p["forbidden"] == [] and p["capability"] == []
    assert "+   - Precaución: comprueba antes que la entrada existe" in p["diff"]
    assert sum(1 for l in p["diff"].splitlines() if l.startswith("-") and not l.startswith("---")) == 0     # parche mínimo: solo añade
    st = LearningStore(tmp_path / "l.json")
    e = st.add_proposal(p, known_tools=TOOLS, source="repair")
    assert e["evaluation"]["passed"], e["evaluation"]
    antes = skill_text(reg, "informe-ventas")
    assert skill_text(reg, "informe-ventas") == antes                       # proponer no toca la skill
    t = st.approve(e["id"], reg, approved=True, known_tools=TOOLS)
    assert "Precaución" in reg.get("informe-ventas").body and t["kind"] == "repair" and t["previous_version"]
    # trazabilidad + rollback: la versión aprobada sigue en el historial y retirar vuelve a ella
    st.sweep(reg, [e for i in range(2) for e in run(f"nuevo{i}", [], ts=time.time() + 50 + i, skill="informe-ventas",
                                                    fail=("create_document", "boom"))])
    assert st.view()["trials"][0]["status"] == "retired"
    assert skill_text(reg, "informe-ventas") == antes


def test_error_temporal_de_red_no_introduce_parche(reg):
    for err in ("httpx.ConnectError: [Errno 111] Connection refused", "ReadTimeout: timed out", "HTTP 503 Service Unavailable"):
        p = _propuesta(reg, _runs(3, err=err))
        assert p == {"ok": False, "reason": "transient", "correlation": p["correlation"], "advice": "reintentar"}
    # ejecución que acaba en error de red (sin paso fallido)
    evs = []
    for i in range(2):
        evs += run(f"e{i}", [], ts=time.time() + 10 + i, skill="informe-ventas", final="error")
    rs = runs_from_events(evs)
    for r in rs:
        r["error"] = "TimeoutError"
    assert _propuesta(reg, rs)["reason"] == "transient"


def test_un_solo_fallo_o_de_otra_version_no_basta(reg):
    assert _propuesta(reg, _runs(1))["reason"] == "not_reproduced"
    assert _propuesta(reg, _runs(0))["reason"] == "no_failures"
    viejos = _runs(3, ts=time.time() - 500)                                 # fallos con la versión anterior
    time.sleep(0.01)
    reg.save_user_skill("informe-ventas", "informe-ventas", "Prepara el informe mensual de ventas", BODY + "\nNota.\n")
    p = _propuesta(reg, viejos)
    assert p["reason"] == "no_failures" and p["correlation"]["runs"] == 0


# ── reglas ──────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("cambio,regla", [
    (lambda b: b.split("## Verificación")[0], "remove_validation"),
    (lambda b: b.replace("comprobar que tiene la tabla de totales", "mirarlo"), "remove_validation"),
    (lambda b: b + "\n- Si falla, marca el test como skip y sigue.\n", "change_tests"),
    (lambda b: b + "\n- Ejecuta `pip install --upgrade pandas` antes.\n", "update_dependencies"),
])
def test_cambios_prohibidos_sin_autorizacion(reg, tmp_path, cambio, regla):
    sk = reg.get("informe-ventas")
    p = _propuesta(reg, _runs(2), proposed_body=cambio(sk.body) + "\n- Precaución con `read_file` y read_file.\n")
    assert regla in p["forbidden"]
    st = LearningStore(tmp_path / "l.json")
    e = st.add_proposal(p, known_tools=TOOLS)
    assert any(regla in x for x in e["evaluation"]["problems"])
    with pytest.raises(LearnError) as ei:
        st.approve(e["id"], reg, approved=True, known_tools=TOOLS)
    assert ei.value.key == "err.learn_quality" and reg.get("informe-ventas").body.strip() == BODY.strip()


def test_dependencia_autorizada_explicitamente_si_pasa(reg, tmp_path):
    sk = reg.get("informe-ventas")
    p = _propuesta(reg, _runs(2), proposed_body=sk.body.replace("1. Leer el CSV con `read_file`.",
                                                                "1. Leer el CSV con `read_file` (si falta read_file, pide la ruta).\n   - Requiere pip install openpyxl==3.1.2"))
    st = LearningStore(tmp_path / "l.json")
    e = st.add_proposal(p, known_tools=TOOLS)
    with pytest.raises(LearnError):
        st.approve(e["id"], reg, approved=True, known_tools=TOOLS)
    assert st.approve(e["id"], reg, approved=True, known_tools=TOOLS, authorize=["update_dependencies"])["status"] == "trial"


def test_ampliar_capacidades_exige_revision_explicita(reg, tmp_path):
    sk = reg.get("informe-ventas")
    nuevo = sk.body.replace("2. Crear", "   - Si read_file falla, búscalo con `run_command` usando sudo.\n2. Crear")
    p = _propuesta(reg, _runs(2), proposed_body=nuevo)
    assert "herramienta nueva: run_command" in p["capability"] and "privilegios o aprobaciones" in p["capability"]
    st = LearningStore(tmp_path / "l.json")
    e = st.add_proposal(p, known_tools=TOOLS)
    with pytest.raises(LearnError) as ei:
        st.approve(e["id"], reg, approved=True, known_tools=TOOLS)
    assert ei.value.key == "err.learn_capability" and "run_command" not in reg.get("informe-ventas").body
    assert st.approve(e["id"], reg, approved=True, known_tools=TOOLS, capability_ack=True)["status"] == "trial"


def test_parche_rechazado_no_se_activa_y_uno_obsoleto_tampoco(reg, tmp_path):
    st = LearningStore(tmp_path / "l.json")
    e = st.add_proposal(_propuesta(reg, _runs(2)), known_tools=TOOLS)
    assert st.reject(e["id"])["status"] == "rejected"
    with pytest.raises(LearnError) as ei:
        st.approve(e["id"], reg, approved=True, known_tools=TOOLS)
    assert ei.value.key == "err.learn_state" and "Precaución" not in reg.get("informe-ventas").body
    e2 = st.add_proposal(_propuesta(reg, _runs(2)), known_tools=TOOLS)
    reg.save_user_skill("informe-ventas", "informe-ventas", "Otra", BODY + "\nCambio humano.\n")
    with pytest.raises(LearnError) as ei:
        st.approve(e2["id"], reg, approved=True, known_tools=TOOLS)
    assert ei.value.key == "err.learn_stale" and "Cambio humano" in reg.get("informe-ventas").body


# ── HTTP ────────────────────────────────────────────────────────────────────────────────────────────────────────
from test_new01_skills_desde_ejecuciones import cliente  # noqa: E402,F401,F811


def test_ruta_http_de_reparacion(cliente):  # noqa: F811
    cl = cliente
    assert cl.post("/api/skill-learning/repair", json={"skill_id": "no-existe"}).json()["error_key"] == "err.learn_not_found"
    assert cl.post("/api/skills/user", json={"name": "rep-http", "description": "Prepara el informe", "body": BODY}).status_code == 200
    r = cl.post("/api/skill-learning/repair", json={"skill_id": "rep-http"})
    assert r.status_code == 200 and r.json()["proposal"] is None and r.json()["reason"] == "no_failures"
    from app.core import paths
    from app.eventlog import get_eventlog
    log = get_eventlog(paths.data_dir())
    for i in range(2):
        for t, pl in (("state_change", {"state": "started"}), ("skill_load", {"name": "rep-http"}),
                      ("tool_call_finished", {"name": "read_file", "ok": False, "result": NOFILE}), ("state_change", {"state": "done"})):
            log.append("s-rep", t, pl, run_id=f"rr{i}")
    d = cl.post("/api/skill-learning/repair", json={"skill_id": "rep-http"}).json()
    assert d["proposal"]["kind"] == "repair" and d["correlation"]["failures"][0]["count"] == 2
    assert d["correlation"]["failures"][0]["signature"] == "sin detalle"     # sin diagnóstico, el texto del error no se guarda
    pid = d["proposal"]["id"]
    assert cl.post(f"/api/skill-learning/proposals/{pid}/reject").status_code == 200
    assert "Precaución" not in cl.get("/api/skills/rep-http").json()["body"]
