"""Fase 4.4: skills desde una conversación (solo con aprobación y validación mecánica) y skills sugeridas (nunca se activan solas)."""
from pathlib import Path

import pytest

from app.skills import drafts
from app.skills.loader import SkillRegistry

GOOD = """## Cuándo usar
Cuando haya que preparar un informe semanal en Word.

## Procedimiento
1. Leer los datos con `read_file`.
2. Crear el documento con `create_document`.

## Errores comunes
Olvidar la fecha en el título.

## Verificación
Abrir el docx y comprobar que tiene las tablas.
"""
TOOLS = {"read_file", "create_document", "write_file"}


def _reg(tmp_path):
    (tmp_path / "f").mkdir()
    return SkillRegistry(tmp_path / "f", tmp_path / "u")


def test_valid_draft_has_no_problems():
    assert drafts.validate_draft("informe-semanal", "Prepara el informe semanal", GOOD, TOOLS) == []


@pytest.mark.parametrize("mutate,needle", [
    (lambda b: b.replace("## Verificación\nAbrir el docx y comprobar que tiene las tablas.\n", ""), "Verificación"),
    (lambda b: b.replace("Abrir el docx y comprobar que tiene las tablas.", "  "), "obligatoria"),
    (lambda b: b + "\nUsa /home/pau/proyectos/datos.csv", "ruta absoluta"),
    (lambda b: b + "\nC:\\Users\\Pau\\x.txt", "ruta absoluta"),
    (lambda b: b + "\napi_key = abcd1234efgh", "secreto"),
    (lambda b: b + "\nsk-abcdefghijklmnopqrstuvwxyz123456", "secreto"),
    (lambda b: b + "\n-----BEGIN RSA PRIVATE KEY-----", "secreto"),
    (lambda b: b.replace("`read_file`", "`leer_todo_el_disco`"), "no existe"),
    (lambda b: b + "x" * 9000, "supera"),
])
def test_invalid_drafts_rejected(mutate, needle):
    p = drafts.validate_draft("informe-semanal", "Prepara el informe semanal", mutate(GOOD), TOOLS)
    assert any(needle in x for x in p), p


def test_name_and_description_rules_and_urls_are_not_paths():
    assert drafts.validate_draft("Informe Semanal", "x", GOOD, TOOLS)
    assert drafts.validate_draft("ok-name", "  ", GOOD, TOOLS)
    assert drafts.validate_draft("ok-name", "x" * 2000, GOOD, TOOLS)
    assert drafts.validate_draft("ok-name", "desc", GOOD + "\nVer https://example.com/home/docs/a", TOOLS) == []      # una URL no es una ruta del equipo
    assert drafts.validate_draft("ok-name", "desc", GOOD + "\nSe guarda en `outputs/informe.docx` y en `mi_archivo.txt`", TOOLS) == []


def test_tool_names_checked_against_the_real_registry():
    real = drafts.known_tool_names()
    assert {"create_document", "read_file", "update_plan"} <= real
    assert drafts.validate_draft("n", "d", GOOD, real) == []


def test_draft_comes_from_events_and_is_invalid_until_the_user_completes_it():
    evs = [{"type": "todo_update", "payload": {"steps": [{"text": "Leer datos"}, {"text": "Crear informe"}]}},
           {"type": "tool_call_finished", "payload": {"name": "read_file", "ok": True}},
           {"type": "tool_call_finished", "payload": {"name": "read_file", "ok": True}},
           {"type": "tool_call_finished", "payload": {"name": "create_document", "ok": False}},
           {"type": "tool_call_finished", "payload": {"name": "update_plan", "ok": True}}]
    d = drafts.draft_from_events(evs, "Informe semanal", "Haz el informe semanal")
    assert d["name"] == "informe-semanal" and d["saved"] is False and d["origin"] == "conversation"
    assert "1. Leer datos" in d["body"] and "`read_file`" in d["body"] and "create_document" not in d["body"]      # solo lo que SE HIZO bien
    assert "update_plan" not in d["body"]
    probs = drafts.validate_draft(d["name"], d["description"], d["body"], TOOLS)
    assert any("Verificación" in x for x in probs)
    assert drafts.validate_draft(d["name"], d["description"], d["body"], TOOLS)       # el texto de ejemplo se señala: no pasa tal cual


def test_no_path_saves_without_explicit_approval(tmp_path):
    reg = _reg(tmp_path)
    for approved in (None, False, "true", 1, "yes"):
        with pytest.raises(PermissionError):
            drafts.save_approved(reg, "informe-semanal", "Prepara el informe", GOOD, approved, TOOLS)
    assert not (tmp_path / "u" / "informe-semanal").exists()
    with pytest.raises(ValueError):
        drafts.save_approved(reg, "informe-semanal", "d", GOOD.replace("Abrir el docx y comprobar que tiene las tablas.", ""), True, TOOLS)
    assert not (tmp_path / "u" / "informe-semanal").exists()


def test_approved_skill_is_marked_and_never_auto_activates(tmp_path):
    reg = _reg(tmp_path)
    sk = drafts.save_approved(reg, "informe-semanal", "Prepara el informe semanal en Word con tablas de ventas", GOOD, True, TOOLS)
    assert sk.metadata["andromeda-origin"] == "conversation" and sk.metadata["andromeda-auto"] == "false"
    assert reg.match("prepara el informe semanal en Word con tablas de ventas", k=3) == []      # nunca se activa sola
    assert "informe-semanal" in reg.skills                                                     # pero existe: /nombre y use_skill la usan


def test_no_agent_tool_can_write_skills():
    from app.agent.registry import build_registry
    reg = build_registry(run_command=True, memory_write=True)
    assert not [n for n in reg.names("act") + reg.names("plan") if "skill" in n]      # el agente no crea ni activa skills por su cuenta


def test_http_flow_requires_approval(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app import create_app
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    c = TestClient(create_app())
    body = {"name": "informe-semanal", "description": "Prepara el informe semanal", "body": GOOD}
    assert c.post("/api/skills/from-conversation", json=body).status_code in (403, 503)
    r = c.post("/api/skills/from-conversation", json={**body, "approved": "true"})
    assert r.status_code in (403, 503)
    chk = c.post("/api/skills/draft/check", json={**body, "body": GOOD.replace("`read_file`", "`no_existe_tool`")})
    assert chk.status_code == 200 and chk.json()["valid"] is False


def _skills():
    from app.skills.loader import Skill
    mk = lambda i, d, b: Skill(id=i, name=i, description=d, body=b)  # noqa: E731
    return {"excel-informes": mk("excel-informes", "Crear hojas de cálculo de Excel con fórmulas y gráficos", "xlsx hoja cálculo fórmulas tablas ventas presupuesto"),
            "revisar-codigo": mk("revisar-codigo", "Revisar código Python y proponer mejoras", "pull request código python revisión pruebas"),
            "resumir-pdf": mk("resumir-pdf", "Resumir documentos PDF largos", "pdf resumen documento páginas capítulos")}


def test_suggestions_have_reason_cap_and_never_activate():
    s = drafts.suggest(_skills(), "necesito una hoja de cálculo de ventas con fórmulas", file_types=["xlsx"])
    assert s and s[0]["id"] == "excel-informes" and "Coincide con" in s[0]["reason"] and len(s) <= 3
    assert drafts.suggest(_skills(), "hola gracias") == []
    assert drafts.suggest({}, "hoja de cálculo de ventas") == []


def test_suggestion_golden_hit_at_1_bm25():
    gold = [("resume este pdf de 200 páginas por capítulos", "resumir-pdf"), ("revisa mi código python y la pull request", "revisar-codigo"),
            ("hazme un presupuesto en hoja de cálculo con fórmulas", "excel-informes"), ("tabla de ventas con fórmulas xlsx", "excel-informes"),
            ("el documento pdf tiene muchos capítulos, haz un resumen", "resumir-pdf"), ("mejoras para este código python con pruebas", "revisar-codigo")]
    hits = sum(1 for q, want in gold if (drafts.suggest(_skills(), q) or [{"id": None}])[0]["id"] == want)
    assert hits / len(gold) >= 0.8, hits          # golden pequeño escrito por mí (optimista); con skills reales y embeddings: sin medir


def test_dismiss_and_never_suggest(tmp_path):
    pr = drafts.SuggestPrefs(tmp_path / "p.json")
    q = "necesito una hoja de cálculo de ventas con fórmulas"
    assert drafts.suggest(_skills(), q, blocked=pr.blocked("c1"))
    pr.dismiss("excel-informes", "c1")
    assert not [x for x in drafts.suggest(_skills(), q, blocked=pr.blocked("c1")) if x["id"] == "excel-informes"]
    assert [x for x in drafts.suggest(_skills(), q, blocked=pr.blocked("c2")) if x["id"] == "excel-informes"]        # descartar es por conversación
    pr.dismiss("excel-informes", never=True)
    assert not [x for x in drafts.suggest(_skills(), q, blocked=pr.blocked("c2")) if x["id"] == "excel-informes"]
    assert drafts.SuggestPrefs(tmp_path / "p.json").blocked("c9") == {"excel-informes"}                              # persiste


def test_la_lista_de_herramientas_coincide_con_el_registro(monkeypatch):
    """`drafts.TOOL_NAMES` se escribe a mano para no cargar el agente al validar una skill: aquí se comprueba que no se queda atrás."""
    from app.agent import data_sql, presentations
    from app.agent.cli_tool import register_cli_tool
    from app.control_plane.tool_registry import build_registry
    monkeypatch.setattr(presentations, "available", lambda: True)
    monkeypatch.setattr(data_sql, "available", lambda: True)
    reg = build_registry(run_command=True, web=True, documents=True, memory=True, memory_write=True)
    register_cli_tool(reg, force=True)
    assert drafts.TOOL_NAMES == set(reg.names("act")) | set(reg.names("plan")), "actualiza TOOL_NAMES en skills/drafts.py"


def test_validar_una_skill_no_carga_el_agente():
    import subprocess
    import sys
    codigo = "import sys; from app.skills import drafts; drafts.known_tool_names(); print('app.control_plane.tool_registry' in sys.modules)"
    r = subprocess.run([sys.executable, "-c", codigo], cwd=Path(__file__).resolve().parents[1] / "backend", capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "False", r.stderr
