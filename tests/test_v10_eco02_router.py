"""ECO-02: router contextual de skills — activación explicable, límites por turno, exclusiones, auditoría y falsos positivos medidos."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.skills.loader import SkillRegistry
from app.skills.router import SkillAudit, SkillExclusions, route

ROOT = Path(__file__).resolve().parents[1]
CASOS = json.loads((ROOT / "tests/fixtures/skills_router_cases.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def reg():
    return SkillRegistry(ROOT / "config/skills")


def test_activacion_explicable(reg):
    d = route(reg, "revisa este pull request y dime si el diff tiene problemas", max_skills=1)
    assert [s.id for s in d.selected] == ["code-review"]
    s = d.selected[0]
    assert s.reason == "match" and s.overlap >= 2 and s.terms, "la activación debe decir por qué"
    assert s.tokens > 0 and d.budget["max_skills"] == 1


def test_explicita_manda_y_se_explica(reg):
    d = route(reg, "/code-review mira esto", max_skills=1)
    assert d.selected[0].id == "code-review" and d.selected[0].reason == "explicit"


def test_exclusion_impide_activacion_automatica_pero_no_la_explicita(reg):
    q = "revisa este pull request y dime si el diff tiene problemas"
    d = route(reg, q, excluded={"code-review"})
    assert "code-review" not in [s.id for s in d.selected]
    d2 = route(reg, "/code-review " + q, excluded={"code-review"})
    assert d2.selected and d2.selected[0].id == "code-review"


def test_limite_de_tokens_y_de_skills(reg):
    q = "revisa este pull request y dime si el diff tiene problemas"
    d = route(reg, q, max_skills=3, max_tokens=5)
    assert d.budget["used_tokens"] <= 5 or len(d.selected) == 1          # nunca se supera el tope con una segunda skill
    assert len(d.selected) <= 3


def test_falsos_positivos_medidos(reg):
    fp = [q for q in CASOS["negativos"] if route(reg, q, max_skills=1).selected]
    aciertos = sum(1 for q, sid in CASOS["positivos"] if sid in [s.id for s in route(reg, q, max_skills=1).selected])
    assert fp == [], f"falsos positivos: {fp}"
    assert aciertos >= len(CASOS["positivos"]) - 1, f"solo {aciertos}/{len(CASOS['positivos'])} activaciones correctas"


def test_skills_no_amplian_permisos(reg):
    d = route(reg, "revisa este pull request y dime si el diff tiene problemas")
    for s in d.as_dict()["selected"]:
        assert "allowed_tools" not in s and "permissions" not in s
    # allowed-tools de la skill sigue siendo solo informativo: el router no devuelve nada que el motor de permisos consuma
    assert "grant" not in json.dumps(d.as_dict())


def test_exclusiones_por_alcance(tmp_path):
    ex = SkillExclusions(tmp_path)
    ex.set("session:c1", "code-review", True)
    ex.set("project:p1", "debugging", True)
    assert ex.excluded_for(conv="c1", project="p1") == {"code-review", "debugging"}
    assert ex.excluded_for(conv="c2", project="p1") == {"debugging"}
    ex.set("session:c1", "code-review", False)
    assert SkillExclusions(tmp_path).excluded_for(conv="c1", project=None) == set()
    with pytest.raises(ValueError):
        ex.set("galaxia:x", "a", True)


def test_auditoria_sin_el_texto_del_usuario(reg, tmp_path):
    q = "revisa este pull request y dime si el diff tiene problemas"
    d = route(reg, q)
    a = SkillAudit(tmp_path / "act.jsonl")
    a.record("c1", d, mode="code")
    fila = json.loads((tmp_path / "act.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert fila["skill"] == "code-review" and fila["reason"] == "match" and fila["conv"] == "c1"
    assert "pull request" not in json.dumps(fila) and "diff" not in json.dumps(fila).replace("code-review", "")
    a2 = SkillAudit(None)                                                  # incógnito: nada al disco
    a2.record("c1", d)
    assert a2.rows()[-1]["skill"] == "code-review"


def test_http_exclusiones_y_explicacion(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setenv("ANDROMEDA_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir()
    from app import create_app
    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8771") as c:
        h = {"X-Andromeda-Token": app.state.session_token, "Origin": "http://127.0.0.1:8771"}
        q = "revisa este pull request y dime si el diff tiene problemas"
        r = c.get("/api/skills/route", params={"q": q}, headers=h).json()
        assert r["selected"][0]["id"] == "code-review" and r["selected"][0]["terms"]
        assert c.post("/api/skills/exclusions", json={"scope": "session:c9", "skill": "code-review", "excluded": True}, headers=h).status_code == 200
        r2 = c.get("/api/skills/route", params={"q": q, "conv": "c9"}, headers=h).json()
        assert "code-review" not in [s["id"] for s in r2["selected"]]
        assert r2["skipped"] and r2["skipped"][0]["why"] == "excluded" or "code-review" in [x["id"] for x in r2["skipped"]]
        assert c.get("/api/skills/exclusions", params={"conv": "c9"}, headers=h).json()["excluded"] == ["code-review"]
        assert c.post("/api/skills/exclusions", json={"scope": "x:1", "skill": "a", "excluded": True}, headers=h).status_code == 400
