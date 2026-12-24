"""NEW-63 — Sesión visible de aprendizaje desde conversaciones pasadas (se ve, se dirige y se para).

Aceptación: el usuario puede detener la sesión y no queda trabajo en marcha ni propuestas aplicadas; las conversaciones excluidas
no se leen; una propuesta no se activa sin revisión. La sesión avanza paso a paso a petición de la interfaz (sin hilo de fondo).
"""
import pytest

from app.skills import drafts
from app.skills.learn_session import SessionManager
from app.skills.loader import SkillRegistry
from app.skills.trial import LearningStore, LearnError

from test_new01_skills_desde_ejecuciones import T0, FakeLog, conv, mundo, run

TOOLS = drafts.known_tool_names()


@pytest.fixture
def entorno(tmp_path):
    (tmp_path / "f").mkdir()
    extra = {"inc": conv("inc", "Prepara el informe mensual de ventas", T0 + 3000, incognito=True)}
    chats, log = mundo(extra, {"inc": run("ri", [("read_file", "a"), ("create_document", "b")], ts=T0 + 3000)})
    return chats, log, LearningStore(tmp_path / "l.json"), SkillRegistry(tmp_path / "f", tmp_path / "u")


def _paso(m, sid, chats, log, st):
    return m.step(sid, chat_store=chats, eventlog=log, store=st, known_tools=TOOLS)


def test_sesion_visible_lee_encuentra_patron_y_propone_sin_activar(entorno):
    chats, log, st, reg = entorno
    m = SessionManager()
    s = m.start(["c0", "c1", "c2", "inc"], consent=True)
    assert s["state"] == "running" and s["pending"] == 4
    for _ in range(4):
        s = _paso(m, s["id"], chats, log, st)
    kinds = [e["kind"] for e in s["log"]]
    assert kinds == ["start", "reading", "reading", "reading", "skipped"]
    assert s["log"][1]["title"] == "Chat c0" and s["log"][1]["usable"] == 1
    assert s["log"][4] == {**s["log"][4], "conv": "inc", "reason": "incognito"} and "inc" not in log.reads
    s = _paso(m, s["id"], chats, log, st)
    assert s["state"] == "done" and [e["kind"] for e in s["log"][5:]] == ["pattern", "proposal", "done"]
    assert s["patterns"] == [{"pattern": ["read_file", "create_document"], "support": 3}]
    props = st.view()["proposals"]
    assert len(props) == 1 and props[0]["status"] == "proposed" and props[0]["source"] == "session"
    assert reg.get(props[0]["payload"]["name"]) is None                     # la sesión no activa nada
    with pytest.raises(LearnError):
        _paso(m, s["id"], chats, log, st)
    # la propuesta sigue el ciclo de NEW-26: solo con aprobación entra a prueba
    assert st.approve(props[0]["id"], reg, approved=True, known_tools=TOOLS)["status"] == "trial"


def test_detener_no_deja_trabajo_ni_propuestas(entorno):
    chats, log, st, reg = entorno
    m = SessionManager()
    s = m.start(["c0", "c1", "c2"], consent=True)
    _paso(m, s["id"], chats, log, st)
    s = m.stop(s["id"])
    assert s["state"] == "stopped" and s["pending"] == 0 and s["runs_seen"] == 0 and s["proposals"] == []
    with pytest.raises(LearnError) as ei:
        _paso(m, s["id"], chats, log, st)
    assert ei.value.key == "err.learn_state"
    assert log.reads == ["c0"] and st.view()["proposals"] == [] and not list((reg.user_skills_dir).glob("*"))
    assert m.stop(s["id"])["state"] == "stopped"                            # parar dos veces no falla


def test_conversaciones_excluidas_no_se_leen_y_el_foco_dirige(entorno):
    chats, log, st, _ = entorno
    m = SessionManager()
    s = m.start(["c0", "c1", "c2"], consent=True)
    _paso(m, s["id"], chats, log, st)
    s = m.steer(s["id"], exclude=["c2", "c0"])
    assert s["queue"] == ["c1"] and s["runs_seen"] == 0                     # lo leído de c0 se olvida
    while s["state"] == "running":
        s = _paso(m, s["id"], chats, log, st)
    assert "c2" not in chats.reads and "c2" not in log.reads
    assert [e["kind"] for e in s["log"]][-2:] == ["no_pattern", "done"] and st.view()["proposals"] == []
    s = m.start(["c0", "c1", "c2"], consent=True, focus="marzo")              # foco: solo cuentan las de marzo → no hay repetición
    while s["state"] == "running":
        s = _paso(m, s["id"], chats, log, st)
    assert s["patterns"] == []


def test_sin_consentimiento_no_empieza(entorno):
    with pytest.raises(LearnError) as ei:
        SessionManager().start(["c0"], consent=None)
    assert ei.value.key == "err.learn_consent"
    with pytest.raises(LearnError):
        SessionManager().view("nope")


# ── HTTP ────────────────────────────────────────────────────────────────────────────────────────────────────────
from test_new01_skills_desde_ejecuciones import _sembrar, cliente  # noqa: E402,F401,F811


def test_rutas_http_de_la_sesion(cliente):  # noqa: F811
    cl = cliente
    _sembrar(cl)
    assert cl.post("/api/skill-learning/sessions", json={"conversations": ["h0"]}).json()["error_key"] == "err.learn_consent"
    assert cl.get("/api/skill-learning/sessions/nope").status_code == 404
    s = cl.post("/api/skill-learning/sessions", json={"conversations": ["h0", "h1", "h2"], "consent": True}).json()
    sid = s["id"]
    s = cl.post(f"/api/skill-learning/sessions/{sid}/step").json()
    assert s["log"][-1]["kind"] == "reading" and s["log"][-1]["conv"] == "h0"
    s = cl.post(f"/api/skill-learning/sessions/{sid}/steer", json={"focus": "ventas"}).json()
    assert s["focus"] == "ventas"
    while s["state"] == "running":
        s = cl.post(f"/api/skill-learning/sessions/{sid}/step").json()
    assert s["state"] == "done" and len(s["proposals"]) == 1
    assert cl.get(f"/api/skill-learning/sessions/{sid}").json()["state"] == "done"
    assert cl.post(f"/api/skill-learning/sessions/{sid}/step").status_code == 409
    name = cl.get("/api/skill-learning").json()["proposals"][0]["payload"]["name"]
    assert cl.get(f"/api/skills/{name}").status_code == 404
    s2 = cl.post("/api/skill-learning/sessions", json={"conversations": ["h0", "h1"], "consent": True}).json()
    assert cl.post(f"/api/skill-learning/sessions/{s2['id']}/stop").json()["state"] == "stopped"
    assert cl.post(f"/api/skill-learning/sessions/{s2['id']}/steer", json={"exclude": ["h1"]}).status_code == 409
