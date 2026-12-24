"""NEW-26 — Graduar y podar lo aprendido: propuesta → evaluación → a prueba → promoción, retirada o caducidad.

Aceptación: una propuesta de baja calidad no llega a producción; una skill a prueba que falla se retira; una que no se usa caduca.
Además: las correcciones del usuario pesan más, promover exige aprobación, todo es revertible y regresión con/sin lo aprendido.
"""
import pytest

from app.skills import drafts, from_runs, trial
from app.skills.loader import SkillRegistry
from app.skills.trial import LearningStore, LearnError

from test_new01_skills_desde_ejecuciones import FakeLog, _collect, mundo, run

TOOLS = drafts.known_tool_names()
DIA = 86400


class Reloj:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def base(tmp_path):
    (tmp_path / "f" / "resumir-pdf").mkdir(parents=True)
    (tmp_path / "f" / "resumir-pdf" / "SKILL.md").write_text(
        "---\nname: resumir-pdf\ndescription: Resume documentos PDF largos en puntos clave\n---\n## Cuándo usar\nPDF largos.\n", encoding="utf-8")
    reg = SkillRegistry(tmp_path / "f", tmp_path / "u")
    reloj = Reloj()
    return reg, LearningStore(tmp_path / "l.json", now=reloj), reloj


def _propuesta(name="informe-ventas"):
    chats, log = mundo()
    return from_runs.propose(_collect(chats, log)["runs"], name=name, known_tools=TOOLS)[0]


def _a_prueba(reg, st, name="informe-ventas"):
    e = st.add_proposal(_propuesta(name), known_tools=TOOLS)
    return st.approve(e["id"], reg, approved=True, known_tools=TOOLS)


def _usos(skill, ts, oks):
    evs = []
    for i, ok in enumerate(oks):
        evs += run(f"u{ts}-{i}", [("read_file", "a.csv")], ts=ts + i * 10, skill=skill, final="done" if ok else "error",
                   fail=None if ok else ("read_file", "boom"))
    return evs


# ── aceptación ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_propuesta_de_baja_calidad_no_llega_a_produccion(base):
    reg, st, _ = base
    p = _propuesta()
    p["support"], p["activation"] = 1, []
    e = st.add_proposal(p, known_tools=TOOLS)
    assert not e["evaluation"]["passed"]
    assert any("menos de 2" in x for x in e["evaluation"]["problems"]) and any("activación" in x for x in e["evaluation"]["problems"])
    with pytest.raises(LearnError) as ei:
        st.approve(e["id"], reg, approved=True, known_tools=TOOLS)
    assert ei.value.key == "err.learn_quality" and reg.get("informe-ventas") is None
    # editarla mal en la revisión tampoco cuela: se vuelve a evaluar
    e2 = st.add_proposal(_propuesta(), known_tools=TOOLS)
    with pytest.raises(LearnError):
        st.approve(e2["id"], reg, approved=True, known_tools=TOOLS, edits={"body": "## Cuándo usar\nsiempre\n"})
    assert reg.get("informe-ventas") is None


def test_skill_a_prueba_que_falla_se_retira_y_queda_en_el_historial(base):
    reg, st, reloj = base
    t = _a_prueba(reg, st)
    assert t["status"] == "trial" and t["previous_version"] is None and reg.get("informe-ventas")
    reloj.t += 100
    acts = st.sweep(reg, _usos("informe-ventas", reloj.t, [False, False]))
    assert acts == [{"skill_id": "informe-ventas", "action": "retired"}]
    assert reg.get("informe-ventas") is None
    assert reg.history("informe-ventas")                                   # revertible: la versión retirada se puede restaurar
    v = st.view()["trials"][0]
    assert v["status"] == "retired" and v["fail_w"] == 2 and [h["event"] for h in v["history"]] == ["trial_start", "retired"]


def test_skill_que_no_se_usa_caduca(base):
    reg, st, reloj = base
    _a_prueba(reg, st)
    reloj.t += (trial.TRIAL_DAYS - 1) * DIA
    assert st.sweep(reg, []) == [] and reg.get("informe-ventas")
    reloj.t += 2 * DIA
    assert st.sweep(reg, []) == [{"skill_id": "informe-ventas", "action": "expired"}]
    assert reg.get("informe-ventas") is None


def test_usos_buenos_la_dejan_lista_y_promover_exige_aprobacion(base):
    reg, st, reloj = base
    _a_prueba(reg, st)
    with pytest.raises(LearnError):
        st.promote("informe-ventas", approved=True)                         # sin demostrar utilidad no se promueve
    reloj.t += 100
    evs = _usos("informe-ventas", reloj.t, [True, True, True])
    evs += run("otra", [("read_file", "x")], ts=reloj.t + 50, skill="otra-skill")       # usos de otra skill no cuentan
    evs += run("vieja", [("read_file", "x")], ts=reloj.t - 1000, skill="informe-ventas")  # ni los anteriores a la prueba
    assert st.sweep(reg, evs) == [{"skill_id": "informe-ventas", "action": "ready"}]
    assert st.sweep(reg, evs) == []                                         # cada ejecución cuenta una vez
    with pytest.raises(LearnError) as ei:
        st.promote("informe-ventas", approved="si")
    assert ei.value.key == "err.learn_approval"
    assert st.promote("informe-ventas", approved=True)["status"] == "promoted"
    assert st.view()["trials"][0]["uses"] == 3


def test_correcciones_del_usuario_pesan_mas(base):
    reg, st, reloj = base
    _a_prueba(reg, st)
    reloj.t += 100
    st.sweep(reg, _usos("informe-ventas", reloj.t, [True]))
    t = st.feedback("informe-ventas", False, "el total sale mal; mi correo es ana@x.es")
    assert t["fail_w"] == trial.CORRECTION_WEIGHT and t["ok_w"] == 1 and "ana@x.es" not in t["feedback"][0]["note"]
    assert st.sweep(reg, []) == [{"skill_id": "informe-ventas", "action": "retired"}]


def test_revertir_vuelve_a_la_version_aprobada_anterior(base, tmp_path):
    reg, st, _ = base
    reg.save_user_skill("informe-ventas", "informe-ventas", "Hecha a mano", "## Cuándo usar\nA mano.\n")
    t = _a_prueba(reg, st)
    assert t["previous_version"] and "Procedimiento repetido" in reg.get("informe-ventas").description
    assert st.revert("informe-ventas", reg)["status"] == "reverted"
    assert reg.get("informe-ventas").description == "Hecha a mano"
    with pytest.raises(LearnError):
        st.revert("informe-ventas", reg)


def test_regresion_con_y_sin_lo_aprendido(base):
    """Lo que está a prueba no contamina: el enrutado de peticiones ajenas es idéntico con y sin la skill aprendida."""
    reg, st, _ = base
    prompts = ["Resume este documento PDF largo en puntos clave", "Hola, ¿qué tal?", "Prepara el informe mensual de ventas de mayo en Word"]
    antes = {p: [s.id for s in reg.match(p)] for p in prompts}
    _a_prueba(reg, st)
    despues = {p: [s.id for s in reg.match(p)] for p in prompts}
    assert antes == despues and antes[prompts[0]] == ["resumir-pdf"]
    assert reg.get("informe-ventas") is not None


# ── HTTP ────────────────────────────────────────────────────────────────────────────────────────────────────────
from test_new01_skills_desde_ejecuciones import _sembrar, cliente  # noqa: E402,F401,F811


def test_rutas_http_del_ciclo(cliente):  # noqa: F811
    cl = cliente
    _sembrar(cl)
    pid = cl.post("/api/skill-learning/propose", json={"conversations": ["h0", "h1", "h2"], "consent": True, "name": "ciclo"}).json()["proposals"][0]["id"]
    assert cl.post(f"/api/skill-learning/proposals/{pid}/approve", json={"approved": True}).status_code == 200
    assert cl.post("/api/skill-learning/trials/ciclo/promote", json={"approved": True}).status_code == 409
    r = cl.post("/api/skill-learning/trials/ciclo/feedback", json={"ok": False, "note": "mal"})
    assert r.status_code == 200 and r.json()["trial"]["fail_w"] == trial.CORRECTION_WEIGHT
    r = cl.post("/api/skill-learning/trials/sweep")
    assert r.status_code == 200 and r.json()["actions"] == [{"skill_id": "ciclo", "action": "retired"}]
    assert cl.get("/api/skills/ciclo").status_code == 404
    assert cl.post("/api/skill-learning/trials/ciclo/revert").status_code == 409
    assert cl.post("/api/skill-learning/trials/nada/feedback", json={"ok": True}).json()["error_key"] == "err.learn_not_found"
    assert cl.get("/api/skill-learning").json()["rules"]["correction_weight"] == trial.CORRECTION_WEIGHT
