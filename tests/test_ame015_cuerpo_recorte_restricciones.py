"""AME-015 — un cuerpo que excede el presupuesto no pierde en silencio sus restricciones."""
from app.skills.loader import SkillRegistry


def _mk(tmp_path, body):
    d = tmp_path / "s"
    d.mkdir()
    (d / "SKILL.md").write_text(f"---\nname: s\ndescription: Hace algo. Úsala cuando quieras.\n---\n{body}", encoding="utf-8")
    return SkillRegistry(tmp_path)


def test_ultima_prohibicion_se_conserva_y_se_avisa_de_lo_omitido(tmp_path):
    relleno = "\n\n".join(f"Paso {i}: " + "detalle " * 40 for i in range(60))
    body = relleno + "\n\nNunca borres archivos ni ejecutes comandos destructivos.\n\nCriterios de salida: responde solo en JSON."
    reg = _mk(tmp_path, body)
    txt, aviso = reg.body_for(reg.skills["s"], max_tokens=500)
    assert "Nunca borres archivos" in txt and "Criterios de salida" in txt
    assert "Paso 0:" in txt and "omitido" in txt and "omitido" in aviso
    assert len(txt) <= 500 * 4 + 200


def test_si_las_restricciones_no_caben_la_skill_no_se_aplica(tmp_path):
    reglas = "\n\n".join(f"Nunca hagas la cosa {i} " + "x" * 200 for i in range(40))
    reg = _mk(tmp_path, "Intro.\n\n" + reglas)
    txt, aviso = reg.body_for(reg.skills["s"], max_tokens=100)
    assert "NO se ha aplicado" in txt and "no se ha activado" in aviso
    assert "Nunca hagas la cosa 0" not in txt


def test_que_cabe_entero_no_cambia(tmp_path):
    reg = _mk(tmp_path, "Haz esto.\n\nNunca hagas aquello.")
    txt, aviso = reg.body_for(reg.skills["s"])
    assert txt == "Haz esto.\n\nNunca hagas aquello." and aviso == ""
