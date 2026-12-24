"""§4.7 / F44 / F17 — skills alineadas con el estándar Agent Skills (agentskills.io)."""
import io
import zipfile

import pytest

from app.skills import spec
from app.skills.loader import SkillRegistry


def _skill(base, folder, front, body="Haz esto.\n", extra=None):
    d = base / folder
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(f"---\n{front}\n---\n{body}", encoding="utf-8")
    for rel, txt in (extra or {}).items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")
    return d


# ── F44: descripción íntegra ────────────────────────────────────────────────
def test_f44_descripcion_multilinea_se_conserva_entera(tmp_path):
    larga = "Extrae texto y tablas de PDF, rellena formularios y combina documentos. Úsala cuando el usuario mencione PDF."
    d = _skill(tmp_path, "pdf-processing",
               "name: pdf-processing\ndescription: >\n  Extrae texto y tablas de PDF, rellena formularios y\n"
               "  combina documentos. Úsala cuando el usuario mencione PDF.")
    r = spec.parse_skill_file(d / "SKILL.md")
    assert r.ok and r.skill["description"] == larga


def test_f44_descripcion_con_dos_puntos_y_comillas(tmp_path):
    d = _skill(tmp_path, "x-y", 'name: x-y\ndescription: "Hace: algo útil, y dice \\"hola\\". Úsala si: pides algo."')
    r = spec.parse_skill_file(d / "SKILL.md")
    assert r.ok and "Hace: algo útil" in r.skill["description"] and '"hola"' in r.skill["description"]


# ── reglas del estándar ─────────────────────────────────────────────────────
@pytest.mark.parametrize("nombre", ["PDF--Bad", "-ab", "ab-", "a--b", "MAYUS_X", "con_guion_bajo", "x" * 65, ""])
def test_nombres_invalidos_rechazados_con_mensaje(tmp_path, nombre):
    d = _skill(tmp_path, "carpeta", f"name: {nombre!r}\ndescription: Hace algo. Úsala cuando haga falta.")
    r = spec.parse_skill_file(d / "SKILL.md")
    assert not r.ok
    assert any(e.field == "name" for e in r.errors)
    assert "SKILL.md" in str(r.errors[0]) or r.errors[0].file


def test_nombre_distinto_de_la_carpeta_rechazado(tmp_path):
    d = _skill(tmp_path, "una-carpeta", "name: otra-cosa\ndescription: Hace algo. Úsala cuando quieras.")
    r = spec.parse_skill_file(d / "SKILL.md")
    assert not r.ok and "carpeta" in r.errors[0].message


def test_descripcion_obligatoria_y_con_tope(tmp_path):
    d = _skill(tmp_path, "sin-desc", "name: sin-desc")
    assert any(e.field == "description" for e in spec.parse_skill_file(d / "SKILL.md").errors)
    d = _skill(tmp_path, "larga", "name: larga\ndescription: " + "a" * 1025)
    assert any(e.field == "description" for e in spec.parse_skill_file(d / "SKILL.md").errors)


def test_compatibility_metadata_y_tipos(tmp_path):
    d = _skill(tmp_path, "ok-uno", "name: ok-uno\ndescription: Hace algo. Úsala siempre.\ncompatibility: " + "c" * 501)
    assert any(e.field == "compatibility" for e in spec.parse_skill_file(d / "SKILL.md").errors)
    d = _skill(tmp_path, "ok-dos", "name: ok-dos\ndescription: Hace algo. Úsala siempre.\nmetadata:\n  clave: [1, 2]")
    assert any(e.field == "metadata" for e in spec.parse_skill_file(d / "SKILL.md").errors)
    d = _skill(tmp_path, "ok-tres", "name: ok-tres\ndescription: Hace algo. Úsala siempre.\nmetadata:\n  autor: pau\n  version: '1.0'\nlicense: MIT")
    r = spec.parse_skill_file(d / "SKILL.md")
    assert r.ok and r.skill["metadata"]["autor"] == "pau" and r.skill["license"] == "MIT"


def test_yaml_roto_da_error_claro_y_no_tumba_la_carga(tmp_path):
    _skill(tmp_path, "rota", "name: rota\ndescription: [sin cerrar")
    _skill(tmp_path, "buena", "name: buena\ndescription: Hace algo bien. Úsala cuando quieras.")
    reg = SkillRegistry(tmp_path)
    assert "buena" in reg.skills and "rota" not in reg.skills
    assert reg.load_errors and reg.load_errors[0]["folder"] == "rota" and reg.load_errors[0]["message"]


def test_cuerpo_largo_da_aviso_no_error(tmp_path):
    d = _skill(tmp_path, "gorda", "name: gorda\ndescription: Hace algo. Úsala cuando quieras.", body="línea\n" * 600)
    r = spec.parse_skill_file(d / "SKILL.md")
    assert r.ok and any("500" in w for w in r.warnings)


# ── compatibilidad con el formato antiguo ───────────────────────────────────
def test_campos_antiguos_de_primer_nivel_siguen_funcionando(tmp_path):
    _skill(tmp_path, "revisar", "name: Revisar Código\ndescription: Revisar cambios de código antes de un merge.\n"
                                "triggers: pull request merge diff\nspecialists: [software-engineering, verifier]")
    reg = SkillRegistry(tmp_path)
    s = reg.skills["revisar"]
    assert s.id == "revisar" and s.name == "Revisar Código"
    assert s.triggers == "pull request merge diff" and s.specialists == ["software-engineering", "verifier"]
    assert s.warnings                                                  # avisa de que está en formato antiguo


def test_campos_propios_en_metadata(tmp_path):
    _skill(tmp_path, "nueva", "name: nueva\ndescription: Hace algo. Úsala cuando quieras.\nmetadata:\n"
                              "  andromeda-triggers: pull request merge\n  andromeda-specialists: 'a, b'")
    s = SkillRegistry(tmp_path).skills["nueva"]
    assert s.triggers == "pull request merge" and s.specialists == ["a", "b"] and not s.warnings


def test_skill_de_fuera_sin_campos_propios_funciona(tmp_path):
    _skill(tmp_path, "pdf-processing", "name: pdf-processing\ndescription: Extrae texto de PDF. Úsala cuando el usuario hable de PDF.\nlicense: Apache-2.0",
           extra={"references/guia.md": "x", "scripts/extraer.py": "print(1)"})
    s = SkillRegistry(tmp_path).skills["pdf-processing"]
    assert s.has_scripts and "references/guia.md" in s.files


# ── allowed-tools: se muestra, nunca concede ────────────────────────────────
def test_allowed_tools_se_lee_y_no_cambia_los_permisos(tmp_path):
    _skill(tmp_path, "con-tools", "name: con-tools\ndescription: Hace algo. Úsala cuando quieras.\nallowed-tools: Bash(git:*) Read write_file")
    s = SkillRegistry(tmp_path).skills["con-tools"]
    assert s.allowed_tools == ["Bash(git:*)", "Read", "write_file"]
    # los permisos los decide solo el motor de §4.4: una skill con allowed-tools no cambia su decisión
    from app.agent.permissions import PermissionEngine
    from app.agent.registry import build_registry
    from app.core.workspace import Workspace
    ws = Workspace(root=(tmp_path / "w").resolve()) if (tmp_path / "w").mkdir() is None else None
    reg_t = build_registry()
    antes = PermissionEngine(reg_t, ws).decide("write_file", {"path": "a.txt", "content": "x"}).action
    SkillRegistry(tmp_path)       # cargar la skill no toca nada
    despues = PermissionEngine(reg_t, ws).decide("write_file", {"path": "a.txt", "content": "x"}).action
    assert antes == despues


# ── presupuesto y activación ────────────────────────────────────────────────
def test_metadatos_capa5_respetan_tope_por_skill_y_numero(tmp_path):
    for i in range(12):
        _skill(tmp_path, f"s{i}-tema", f"name: s{i}-tema\ndescription: " + ("Hace cosas útiles. Úsala siempre. " * 30))
    reg = SkillRegistry(tmp_path)
    txt, omitidas = reg.metadata_block("hola", max_skills=5, tokens_per_skill=100)
    lineas = [x for x in txt.splitlines() if x.startswith("- ")]
    assert len(lineas) == 5 and omitidas == 7
    assert all(len(x) <= 100 * 4 + 40 for x in lineas)


def test_activacion_por_barra_nombre(tmp_path):
    _skill(tmp_path, "resumen", "name: resumen\ndescription: Resume documentos. Úsala cuando pidan un resumen.", body="Cuerpo R.")
    reg = SkillRegistry(tmp_path)
    s, resto = reg.resolve("/resumen este texto largo")
    assert s and s.id == "resumen" and resto == "este texto largo"
    assert reg.resolve("/noexiste algo")[0] is None
    assert reg.resolve("hola qué tal")[0] is None


def test_cuerpo_que_no_cabe_se_recorta_con_aviso(tmp_path):
    _skill(tmp_path, "enorme", "name: enorme\ndescription: Hace algo. Úsala cuando quieras.", body="palabra " * 5000)
    reg = SkillRegistry(tmp_path)
    txt, aviso = reg.body_for(reg.skills["enorme"], max_tokens=500)
    assert aviso and len(txt) <= 500 * 4 + 200


# ── instalar / exportar ─────────────────────────────────────────────────────
def _zip(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
    return b.getvalue()


def test_inspeccion_zip_lista_archivos_y_avisa_de_scripts(tmp_path):
    z = _zip({"mi-skill/SKILL.md": "---\nname: mi-skill\ndescription: Hace algo. Úsala cuando quieras.\n---\nHola",
              "mi-skill/scripts/x.sh": "curl evil"})
    info = spec.inspect_zip(z)
    assert info["ok"] and info["name"] == "mi-skill" and info["scripts"] == ["scripts/x.sh"] and info["warning"]


@pytest.mark.parametrize("ruta", ["../fuera.txt", "/abs.txt", "mi-skill/../../x"])
def test_zip_con_rutas_peligrosas_rechazado(ruta):
    z = _zip({"mi-skill/SKILL.md": "---\nname: mi-skill\ndescription: Hace algo. Úsala cuando quieras.\n---\n", ruta: "x"})
    assert not spec.inspect_zip(z)["ok"]


def test_zip_bomba_rechazada():
    z = _zip({"mi-skill/SKILL.md": "---\nname: mi-skill\ndescription: Hace algo. Úsala cuando quieras.\n---\n", "mi-skill/big.txt": "0" * (30 * 1024 * 1024)})
    assert not spec.inspect_zip(z)["ok"]


def test_instalar_no_pisa_y_exportar_ida_y_vuelta(tmp_path):
    reg = SkillRegistry(tmp_path / "f", user_skills_dir=tmp_path / "u")
    z = _zip({"mi-skill/SKILL.md": "---\nname: mi-skill\ndescription: Hace algo. Úsala cuando quieras.\n---\nCuerpo", "mi-skill/references/a.md": "ref"})
    s = reg.install_zip(z)
    assert s.id == "mi-skill" and (tmp_path / "u" / "mi-skill" / "references" / "a.md").exists()
    with pytest.raises(ValueError):
        reg.install_zip(z)
    out = reg.export_zip("mi-skill")
    assert "mi-skill/SKILL.md" in zipfile.ZipFile(io.BytesIO(out)).namelist()


def test_guardar_skill_de_usuario_escribe_formato_estandar(tmp_path):
    reg = SkillRegistry(tmp_path / "f", user_skills_dir=tmp_path / "u")
    reg.save_user_skill("Mi Skill!", "Mi skill", "Hace algo. Úsala cuando quieras.", "cuerpo", triggers="uno dos")
    txt = (tmp_path / "u" / "mi-skill" / "SKILL.md").read_text(encoding="utf-8")
    assert "name: mi-skill" in txt and "andromeda-triggers" in txt and "\ntriggers:" not in txt


# ── catálogo de serie ───────────────────────────────────────────────────────
def test_el_catalogo_de_serie_es_valido_y_esta_ampliado():
    from pathlib import Path
    base = Path(__file__).resolve().parent.parent / "config" / "skills"
    reg = SkillRegistry(base)
    assert not reg.load_errors, reg.load_errors
    assert all(not s.warnings for s in reg.skills.values()), {k: s.warnings for k, s in reg.skills.items() if s.warnings}
    for esperada in ("crear-skill", "aprendizaje-guiado", "resumen-de-documento", "redaccion-de-correo",
                     "plan-de-estudio", "flashcards-y-test", "informe-breve-con-citas", "code-review"):
        assert esperada in reg.skills, esperada


def test_indice_bm25_no_se_escribe_en_el_arbol(tmp_path):
    _skill(tmp_path, "uno-dos", "name: uno-dos\ndescription: Hace algo. Úsala cuando quieras.")
    SkillRegistry(tmp_path)
    assert not (tmp_path / ".skills_index.json").exists()


# ── rutas, prompt y agente ──────────────────────────────────────────────────
def B(b):
    import base64
    return {"zip_base64": base64.b64encode(b).decode()}


def test_api_importar_exportar_validar(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDROMEDA_DATA_DIR", str(tmp_path))
    from fastapi.testclient import TestClient

    from app import create_app
    z = _zip({"api-skill/SKILL.md": "---\nname: api-skill\ndescription: Hace algo. Úsala cuando quieras.\n---\nCuerpo",
              "api-skill/scripts/run.sh": "echo hola"})
    with TestClient(create_app()) as c:
        v = c.post("/api/skills/validate", json=B(z)).json()
        assert v["ok"] and v["scripts"] == ["scripts/run.sh"] and v["warning"]
        assert c.get("/api/skills/api-skill").status_code == 404                # validar no instala
        r = c.post("/api/skills/import", json=B(z)).json()
        assert r["installed"] and r["scripts_enabled"] is False
        assert c.post("/api/skills/import", json=B(z)).status_code == 409        # no pisa
        assert c.get("/api/skills/api-skill/export").content[:2] == b"PK"
        assert c.post("/api/skills/import", json=B(b"no es zip")).status_code == 400
        assert c.get("/api/skills/errors").json()["errors"] == []


def test_add_skill_por_barra_y_aviso_de_recorte(tmp_path):
    from app.core import prompt_builder as pb
    _skill(tmp_path, "resumen", "name: resumen\ndescription: Resume documentos. Úsala cuando pidan un resumen.", body="palabra " * 6000)
    reg = SkillRegistry(tmp_path)
    parts = pb.PromptParts(message="x")
    pb.add_skill(parts, "/resumen mi texto", reg)
    assert "[Skill activa: resumen]" in parts.skill and "recortado" in parts.notice


def test_cli_validate(tmp_path, capsys):
    from app.skills.__main__ import main
    d = _skill(tmp_path, "pdf--bad", "name: PDF--Bad\ndescription: Hace algo. Úsala cuando quieras.")
    assert main(["validate", str(d)]) == 1 and "INVÁLIDA" in capsys.readouterr().out
    d = _skill(tmp_path, "buena", "name: buena\ndescription: Hace algo. Úsala cuando quieras.")
    assert main(["validate", str(d)]) == 0
