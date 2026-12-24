"""NEW-71 — proactividad según feedback (sobre NEW-02): desenlaces aceptada/rechazada/ignorada/pospuesta; los rechazos PROPONEN una
regla de silencio (no la aplican); las reglas están versionadas y se pueden revertir; una regla nunca ejecuta efectos."""
import json

import pytest

from app.core import next_step as N


class Reloj:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def ns(tmp_path):
    for i in range(12):
        (tmp_path / f"d{i}.pdf").write_bytes(b"%PDF-1")
    s = N.NextSteps(tmp_path / "ns.json", clock=Reloj(), root=tmp_path)
    s.set_prefs({"per_hour": 20})
    return s


def _doc(ns, i, conv="c1"):
    return ns.observe("create_document", {"path": f"d{i}.pdf"}, "ok", conv)


def test_rechazos_repetidos_proponen_regla_de_silencio_sin_aplicarla(ns):
    for i in range(3):
        ns.dismiss(_doc(ns, i)["id"])
    props = ns.rule_proposals()
    assert [p["trigger"] for p in props] == ["review_export"]
    assert props[0]["applied"] is False and props[0]["executes"] is False
    assert props[0]["evidence"] == {"last": 3, "rejected_or_ignored": 3}
    assert ns.prefs()["muted"] == {}                                              # proponer no aplica
    assert ns.outcomes()["review_export"]["rejected"] == 3


def test_ignoradas_por_caducidad_cuentan_y_aceptar_reciente_frena_la_propuesta(ns):
    for i in range(3):
        _doc(ns, i, conv=f"c{i}")                                                  # cada una en su conversación
        ns.clock.t += N.TTL + 1                                                    # caduca sin respuesta → ignorada
    assert ns.outcomes()["review_export"]["ignored"] >= 2
    p = _doc(ns, 9, conv="c9")
    ns.accept(p["id"], "c9")
    assert ns.rule_proposals() == []                                               # aceptó hace poco: no se propone silenciar


def test_posponer_no_ejecuta_y_se_registra(ns):
    p = _doc(ns, 1)
    r = ns.postpone(p["id"], 30)
    assert r["executed"] is False and r["expires_at"] == ns.clock.t + 1800
    assert ns.outcomes()["review_export"]["postponed"] == 1
    with pytest.raises(N.NextStepError):
        ns.postpone(p["id"], 0)


def test_aplicar_la_regla_es_un_cambio_versionado_y_revertir_funciona(ns):
    for i in range(3):
        ns.dismiss(_doc(ns, i)["id"])
    v_antes = json.loads(ns.path.read_text())["version"]
    regla = ns.rule_proposals()[0]["rule"]
    ns.set_prefs(regla)
    assert "review_export" in ns.prefs()["muted"]
    assert _doc(ns, 5) is None                                                    # silenciado: no se crea nada
    ns.revert_prefs(v_antes)
    assert ns.prefs()["muted"] == {}
    assert _doc(ns, 6) is not None
    with pytest.raises(N.NextStepError):
        ns.revert_prefs(999)


def test_los_desenlaces_no_guardan_contenido(ns):
    p = ns.observe("create_document", {"path": "d1.pdf", "content": "SECRETO"}, "ok", "c1")
    ns.dismiss(p["id"])
    assert "SECRETO" not in ns.path.read_text()
    assert set(json.loads(ns.path.read_text())["outcomes"][0]) == {"trigger", "outcome", "t"}


def test_rutas_http(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    for i in range(4):
        (tmp_path / f"r{i}.pdf").write_bytes(b"x")
    s = N.NextSteps(tmp_path / "ns.json", root=tmp_path)
    monkeypatch.setattr(N, "_STORE", s)
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    with TestClient(create_app()) as c:
        p = s.observe("create_document", {"path": "r0.pdf"}, "ok", "c1")
        assert c.post(f"/api/next-step/{p['id']}/postpone", json={"minutes": 10}).json()["executed"] is False
        assert c.post(f"/api/next-step/{p['id']}/postpone", json={"minutes": "x"}).json()["error_key"] == "err.invalid_request"
        c.post(f"/api/next-step/{p['id']}/dismiss")
        r = c.get("/api/next-step/rules").json()
        assert r["outcomes"]["review_export"] == {"accepted": 0, "rejected": 1, "ignored": 0, "postponed": 1}
        assert r["proposals"] == []
        v = json.loads(s.path.read_text()).get("version", 0)
        c.put("/api/next-step/prefs", json={"enabled": False})
        assert c.post("/api/next-step/prefs/revert", json={"version": v}).json()["prefs"]["enabled"] is True
        assert c.post("/api/next-step/prefs/revert", json={"version": "x"}).json()["error_key"] == "err.invalid_request"
