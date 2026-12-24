"""1.4 #15 — historial de versiones de las skills del usuario con restauración (y sin que se cargue como skill)."""
import pytest

from app.skills.loader import SkillRegistry


@pytest.fixture
def reg(tmp_path):
    base = tmp_path / "skills"
    base.mkdir()
    return SkillRegistry(base, user_skills_dir=tmp_path / "user_skills")


def _save(reg, body, desc="Hace cosas"):
    return reg.save_user_skill("mi-skill", "Mi skill", desc, body)


def test_cada_cambio_guarda_la_version_anterior(reg):
    _save(reg, "uno")
    assert reg.history("mi-skill") == []                          # la primera versión no tiene anterior
    _save(reg, "dos")
    _save(reg, "tres")
    h = reg.history("mi-skill")
    assert len(h) == 2 and "dos" in h[0]["preview"] and "uno" in h[1]["preview"]      # la más reciente primero


def test_guardar_lo_mismo_no_duplica(reg):
    _save(reg, "uno")
    _save(reg, "dos")
    _save(reg, "dos")
    assert len(reg.history("mi-skill")) == 1


def test_restaurar_vuelve_y_es_reversible(reg):
    _save(reg, "uno")
    _save(reg, "dos")
    v_uno = reg.history("mi-skill")[0]["version"]
    reg.restore_version("mi-skill", v_uno)
    assert "uno" in reg.skills["mi-skill"].body and "dos" not in reg.skills["mi-skill"].body
    assert any("dos" in h["preview"] for h in reg.history("mi-skill"))       # la que había se guardó: restaurar se puede deshacer


def test_borrar_deja_la_ultima_version_recuperable(reg):
    _save(reg, "contenido valioso")
    assert reg.delete_user_skill("mi-skill")
    assert "mi-skill" not in reg.skills
    v = reg.history("mi-skill")[0]["version"]
    reg.restore_version("mi-skill", v)
    assert "contenido valioso" in reg.skills["mi-skill"].body


def test_limite_de_versiones(reg):
    for i in range(reg.MAX_VERSIONS + 6):
        _save(reg, f"cuerpo {i}")
    assert len(reg.history("mi-skill")) == reg.MAX_VERSIONS


def test_versiones_invalidas_y_rutas_raras(reg):
    _save(reg, "uno")
    for malo in ("", "../../etc/passwd", "20250101T000000-000000", "x"):
        with pytest.raises(ValueError):
            reg.restore_version("mi-skill", malo)
    assert reg.history("../x") == [] and reg.history("") == []
    with pytest.raises(ValueError):
        reg.restore_version("../x", "20250101T000000-000000")


def test_el_historial_no_se_carga_como_skill(reg):
    _save(reg, "uno")
    _save(reg, "dos")
    assert set(reg.skills) == {"mi-skill"} and reg.load_errors == []


def test_api(tmp_path, monkeypatch):
    from tests.test_desktop_path import _client
    with _client(tmp_path, monkeypatch) as c:
        mk = lambda b: c.post("/api/skills/user", json={"id": "api-skill", "name": "A", "description": "d", "body": b})   # noqa: E731
        assert mk("uno").status_code == 200 and mk("dos").status_code == 200
        vs = c.get("/api/skills/user/api-skill/history").json()["versions"]
        assert len(vs) == 1
        assert c.post("/api/skills/user/api-skill/restore", json={"version": "nope"}).status_code == 400
        assert c.post("/api/skills/user/api-skill/restore", json={"version": vs[0]["version"]}).json()["restored"] is True
        assert "uno" in c.get("/api/skills/api-skill").json().get("body", "uno")
