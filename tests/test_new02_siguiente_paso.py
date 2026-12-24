"""NEW-02 — Siguiente paso útil: propuestas de acción deterministas con evidencia/ámbito/coste/caducidad.

Aceptación: aparece una vez; descartar no ejecuta; cambio de tarea o de destino invalida; ruido (tope/hora, silenciar, horas de
silencio); privacidad (sin contenido ni incógnito); el silencio nunca ejecuta. Sin modelo ni red."""
import asyncio

import pytest

from app.core import next_step as N


class Reloj:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def ns(tmp_path):
    (tmp_path / "inf.pdf").write_bytes(b"%PDF-1")
    return N.NextSteps(tmp_path / "ns.json", clock=Reloj(), root=tmp_path)


def _doc(ns, conv="c1", path="inf.pdf", result="ok"):
    return ns.observe("create_document", {"path": path, "content": "SECRETO del cuerpo"}, result, conv)


def test_propuesta_completa_y_una_sola_vez(ns):
    p = _doc(ns)
    assert p["trigger"] == "review_export" and p["operation"] == {"tool": "read_document", "args": {"path": "inf.pdf"}}
    assert p["evidence"] == [{"tool": "create_document", "file": "inf.pdf"}] and p["cost"] == "low"
    assert p["expires_at"] > p["created_at"] and p["scope"]["conv"] == "c1"
    assert "SECRETO" not in ns.path.read_text()                                   # privacidad: nunca el contenido
    assert _doc(ns) is None and len(ns.list("c1")) == 1                           # aparece una vez


def test_sin_conversacion_fallo_o_herramienta_ajena_no_propone(ns):
    assert _doc(ns, conv="") is None                                              # incógnito / sin id
    assert _doc(ns, result={"ok": False}) is None
    assert ns.observe("read_file", {"path": "inf.pdf"}, "ok", "c1") is None
    assert ns.observe("write_file", {}, "ok", "c1") is None                       # sin destino


def test_descartar_no_ejecuta_y_aceptar_solo_pide_autorizacion(ns):
    p = _doc(ns)
    ns.dismiss(p["id"])
    assert ns.list("c1") == []
    p2 = ns.observe("write_file", {"path": "inf.pdf"}, "ok", "c1")
    r = ns.accept(p2["id"], "c1")
    assert r == {"operation": {"tool": "read_file", "args": {"path": "inf.pdf"}}, "requires_authorization": True, "executed": False}
    with pytest.raises(N.NextStepError) as e:
        ns.accept(p2["id"], "c1")                                                 # consumida
    assert e.value.key == "err.next_step_missing"


def test_cambio_de_tarea_destino_o_tiempo_invalida(ns, tmp_path):
    ns.set_prefs({"per_hour": 20})
    p = _doc(ns)
    with pytest.raises(N.NextStepError) as e:
        ns.accept(p["id"], "otra")                                                # otra tarea
    assert e.value.key == "err.next_step_stale"
    p = _doc(ns, path="b.pdf")
    (tmp_path / "b.pdf").write_bytes(b"nuevo destino")                            # el destino cambió tras proponer
    with pytest.raises(N.NextStepError):
        ns.accept(p["id"], "c1")
    (tmp_path / "c.pdf").write_bytes(b"x")
    p = _doc(ns, path="c.pdf")
    assert ns.observe("write_file", {"path": "c.pdf"}, "ok", "c2")                 # trabajo en otra conversación
    assert all(i["conv"] == "c2" for i in N.json.loads(ns.path.read_text())["items"])
    (tmp_path / "d.pdf").write_bytes(b"x")
    p = _doc(ns, path="d.pdf", conv="c3")
    ns.clock.t += N.TTL + 1
    assert ns.list("c3") == []                                                    # caducada
    with pytest.raises(N.NextStepError):
        ns.accept(p["id"], "c3")


def test_ruido_tope_silenciar_y_horas(ns):
    ns.set_prefs({"per_hour": 2})
    assert _doc(ns, path="a1.pdf") and _doc(ns, path="a2.pdf") and _doc(ns, path="a3.pdf") is None
    ns.clock.t += 3601
    ns.set_prefs({"mute": {"trigger": "review_export", "minutes": 10}})
    assert _doc(ns, path="a4.pdf") is None
    ns.clock.t += 601
    assert _doc(ns, path="a5.pdf")
    ns.set_prefs({"mute": {"trigger": "review_export"}})                           # para siempre
    ns.clock.t += 3601
    assert _doc(ns, path="a6.pdf") is None
    ns.set_prefs({"mute": {"trigger": "review_export", "minutes": -1}, "quiet": [0, 23]})
    h = N.time.localtime(ns.clock()).tm_hour
    ns.set_prefs({"quiet": [h, (h + 1) % 24]})
    assert _doc(ns, path="a7.pdf") is None                                         # horas de silencio: ni se encola
    ns.set_prefs({"quiet": None, "enabled": False})
    assert _doc(ns, path="a8.pdf") is None
    with pytest.raises(N.NextStepError):
        ns.set_prefs({"mute": {"trigger": "inventado"}})


def test_hook_post_tool_solo_en_conversacion_y_nunca_bloquea(tmp_path, monkeypatch):
    from app.core import permissions as P
    from app.core.hooks import HookEngine
    s = N.NextSteps(tmp_path / "ns.json", root=tmp_path)
    monkeypatch.setattr(N, "_STORE", s)
    eng = HookEngine()
    N.install(eng)
    P.session_for(None, incognito=True)
    out = asyncio.run(eng.run("post_tool", tool="create_document", args={"path": "x.pdf"}, result="ok"))
    assert out.action == "allow" and N.json.loads((tmp_path / "ns.json").read_text() if (tmp_path / "ns.json").exists() else "{}").get("items", []) == []
    P.session_for("conv-hook", new=True)
    asyncio.run(eng.run("post_tool", tool="create_document", args={"path": "x.pdf"}, result="ok"))
    assert [i["conv"] for i in s.list("conv-hook")] == ["conv-hook"]


def test_rutas_http(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    (tmp_path / "r.pdf").write_bytes(b"x")
    s = N.NextSteps(tmp_path / "ns.json", root=tmp_path)
    monkeypatch.setattr(N, "_STORE", s)
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        p = s.observe("create_document", {"path": "r.pdf"}, "ok", "c1")
        r = c.get("/api/next-step", params={"conv": "c1"}).json()
        assert [i["id"] for i in r["items"]] == [p["id"]] and "fp" not in r["items"][0]
        assert c.get("/api/next-step").json()["items"] == []
        assert c.post(f"/api/next-step/{p['id']}/accept", json={"conv": "otra"}).json()["error_key"] == "err.next_step_stale"
        p = s.observe("write_file", {"path": "r.pdf"}, "ok", "c1")
        assert c.post(f"/api/next-step/{p['id']}/accept", json={"conv": "c1"}).json()["executed"] is False
        p = s.observe("create_document", {"path": "r2.pdf"}, "ok", "c1")
        assert c.post(f"/api/next-step/{p['id']}/dismiss").json() == {"ok": True, "executed": False}
        assert c.put("/api/next-step/prefs", json={"per_hour": "x"}).json()["error_key"] == "err.invalid_request"
        assert c.put("/api/next-step/prefs", json={"quiet": [22, 7]}).json()["quiet"] == [22, 7]
