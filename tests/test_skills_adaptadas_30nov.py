"""Skills adaptadas de terceros (30-nov): config/skills/adaptadas/ — skills con licencia MIT reescritas para modelos locales.

Comprueba: carga con el loader real y lint estricto con plantilla; sin enlaces (ni simbólicos ni URL) ni scripts; sin red
(`andromeda-network: none`); solo herramientas que existen en Andromeda; atribución y licencia (PROCEDENCIA.json + NOTICE.md);
activación determinista con el router (como si hubieran pasado el gate) sin romper la de las demás skills; y que siguen
«pendientes» hasta que un gate con modelo real se registre en `gate.json`. También vigila las mejoras hechas a las skills de
los plugins propios (lint sin avisos) y a las que se pisaban (code-review/technical-writing, documentos/crear-*).
"""
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

from app.skills import lint, policy, spec
from app.skills.loader import CATEGORIES, SkillRegistry, file_sha, write_gate

ROOT = Path(__file__).resolve().parents[1]
CFG = ROOT / "config/skills"
ADAP = CFG / "adaptadas"
LLM = CFG / "llm"
EVALS = ROOT / "eval/skills"
ESPERADAS = {"mensaje-de-commit", "notas-de-version", "auditoria-de-dependencias", "onboarding-de-repositorio", "tdd-rojo-verde",
             "diseno-esquema-bd", "secretos-y-env", "caza-de-amenazas-en-logs", "diseno-rag", "slo-y-alertas", "pipeline-ci",
             "despliegue-modelo-ml", "perfilado-de-rendimiento", "plan-en-archivos", "verificar-antes-de-terminar"}
PERMISIVAS = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "CC0-1.0", "CC-BY-4.0"}
# Identificadores entre comillas invertidas que NO son herramientas (columnas, archivos, funciones de ejemplo).
NO_HERRAMIENTAS = {"created_at", "updated_at", "id_rsa", "precio_final", "task_plan", "pi_probe"}
_PREFIJO_HERRAMIENTA = re.compile(r"^(read|write|edit|list|find|search|run|fetch|web|memory|use|skill|update|create|query|apply|"
                                  r"command|artifact|draft|subagent|context|current|generate|delete|move|copy)_[a-z_]+$")


def _ids(d: Path) -> set[str]:
    return {p.name for p in d.iterdir() if (p / "SKILL.md").is_file()}


def _herramientas_reales() -> set[str]:
    from app.agent.permission_matrix import registro_completo
    from app.agent.skill_tools import register_skill_tools
    from app.agent.tools import ToolRegistry
    r = ToolRegistry()
    register_skill_tools(r)
    return set(registro_completo()._tools) | set(r._tools) | {"explore", "draft_email", "read_email", "list_inbox",
                                                                         "skill_script"}


def _registro(plugins: bool = False, candidatas=None) -> SkillRegistry:
    reg = SkillRegistry(CFG)
    reg.candidates = set(ESPERADAS | _ids(LLM)) if candidatas is None else set(candidatas)   # como si todas hubieran pasado el gate
    if plugins:
        reg.set_extra_dirs([(p / "skills", p.name) for p in sorted((ROOT / "config/plugins").iterdir())
                            if p.name != "claude" and (p / "skills").is_dir()])
    reg.reload()
    return reg


def test_categoria_registrada_y_biblioteca_completa():
    assert "adaptadas" in CATEGORIES
    assert ESPERADAS <= _ids(ADAP)                     # 01-dic: la ronda 2 añade más (tests/test_skills_ronda2_01dic.py)
    reg = SkillRegistry(CFG)
    reg.reload()
    assert ESPERADAS <= set(reg.skills) and not [e for e in reg.load_errors if "adaptadas" in e["path"]]


@pytest.mark.parametrize("sid", sorted(ESPERADAS))
def test_carga_estandar_y_lint_estricto_sin_avisos(sid):
    r = spec.parse_skill_file(ADAP / sid / "SKILL.md")
    assert r.ok and not r.skill["legacy"] and not r.warnings, (sid, r.errors, r.warnings)
    sk = r.skill
    assert re.search(r"Úsala (cuando|antes)", sk["description"]) and len(sk["description"]) <= 1024
    assert lint.lint_folder(ADAP / sid, strict=True, plantilla=True) == []          # ni errores ni avisos
    assert spec.est_tokens(sk["body"]) <= lint.BODY_TOKENS_WARN                     # corto para modelos pequeños
    assert "## Ejemplo" in sk["body"]                                               # ejemplo concreto
    trig = sk["triggers"].split()
    assert len(trig) >= 10 and sk["metadata"].get("andromeda-display-name")


@pytest.mark.parametrize("sid", sorted(ESPERADAS))
def test_sin_enlaces_ni_scripts_ni_red(sid):
    d = ADAP / sid
    archivos = [p for p in d.rglob("*")]
    assert not any(p.is_symlink() for p in [d, *archivos]), "sin enlaces simbólicos"
    assert {p.relative_to(d).as_posix() for p in archivos if p.is_file()} == {"SKILL.md", "assets/casos.json", "references/criterio.md"}, "solo instrucciones y recursos de datos, sin scripts"
    raw = (d / "SKILL.md").read_text(encoding="utf-8")
    assert not re.search(r"https?://|www\.", raw), "sin URL dentro de la skill"
    assert "!`" not in raw, "sin contexto dinámico"
    reg = _registro()
    sk = reg.get(sid)
    assert sk.metadata.get("andromeda-network") == "none"
    assert policy.network(sk) == [] and policy.effective_network(sk) == []        # mientras está activa: sin red
    assert not {"fetch_url", "web_search"} & set(sk.allowed_tools)
    assert not re.search(r"`(fetch_url|web_search)`", sk.body)


def test_solo_herramientas_que_existen():
    reales = _herramientas_reales()
    for sid in sorted(ESPERADAS):
        sk = spec.parse_skill_file(ADAP / sid / "SKILL.md").skill
        assert set(sk["allowed_tools"]) <= reales, (sid, set(sk["allowed_tools"]) - reales)
        for tok in re.findall(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`", sk["body"]):
            assert tok in reales or tok in NO_HERRAMIENTAS, (sid, tok)
            if tok in reales:
                assert tok in sk["allowed_tools"], f"{sid}: usa `{tok}` sin declararlo en allowed-tools"


def test_skills_existentes_no_nombran_herramientas_inexistentes():
    reales = _herramientas_reales()
    mds = [*CFG.glob("*/SKILL.md"), *LLM.glob("*/SKILL.md"),
           *[p for p in (ROOT / "config/plugins").glob("*/skills/*/SKILL.md") if p.parts[-4] != "claude"]]
    for md in mds:
        for tok in re.findall(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)", md.read_text(encoding="utf-8")):
            if _PREFIJO_HERRAMIENTA.match(tok):
                assert tok in reales, f"{md.parent.name}: «{tok}» no es una herramienta de Andromeda"


def test_atribucion_y_licencia():
    prov = json.loads((ADAP / "PROCEDENCIA.json").read_text(encoding="utf-8"))
    assert prov["categoria"] == "adaptadas" and ESPERADAS <= set(prov["skills"])
    notice = (ADAP / "NOTICE.md").read_text(encoding="utf-8")
    assert "Permission is hereby granted" in notice and "Copyright (c) 2025 Alireza Rezvani" in notice
    for sid, v in prov["skills"].items():
        assert v["origen"] == "externa-adaptada" and v["licencia_origen"] in PERMISIVAS and v["licencia"] in PERMISIVAS
        assert re.fullmatch(r"[0-9a-f]{40}", v["commit"]) and v["repositorio"] and v["ruta_origen"] and v["autor"]
        assert v["url"] == f"https://github.com/{v['repositorio']}" and v["url"] in notice and v["commit"] in notice
        assert sid in notice and v["sha256"] == file_sha(ADAP / sid / "SKILL.md")
        assert v["plantilla_ok"] and not v["ejecutable"] and v["evaluacion_casos"] >= 17 and v["red"] == "none"
    sys.path.insert(0, str(ROOT / "scripts"))
    import skills_catalog
    assert skills_catalog.adaptadas_ok(skills_catalog.build_adaptadas()) == []
    assert "adaptadas" in (ROOT / "docs/catalogo-skills.md").read_text(encoding="utf-8")


def test_pendientes_hasta_gate_real_y_gate_las_acepta(tmp_path):
    reg = SkillRegistry(CFG)
    reg.reload()
    for sid in ESPERADAS:                                                    # sin gate.json: solo con «/nombre»
        sk = reg.get(sid)
        assert sk.metadata.get("andromeda-review") == "pending" and not policy.model_may_invoke(sk)
        assert reg.resolve(f"/{sid} hola")[0].id == sid
    assert all(sk.id not in ESPERADAS for sk in reg.match("Escríbeme el mensaje de commit para estos cambios", k=3))
    base = tmp_path / "skills"
    shutil.copytree(ADAP / "mensaje-de-commit", base / "adaptadas" / "mensaje-de-commit")
    md = base / "adaptadas" / "mensaje-de-commit" / "SKILL.md"
    write_gate(base / "adaptadas", "mensaje-de-commit", {"passed": True, "sha256": file_sha(md), "model": "ollama:x"})
    r2 = SkillRegistry(base)
    r2.reload()
    sk = r2.get("mensaje-de-commit")
    assert "andromeda-review" not in sk.metadata and policy.model_may_invoke(sk)
    md.write_text(md.read_text(encoding="utf-8") + "\nCambio.\n", encoding="utf-8")   # otro SKILL.md: el gate ya no vale
    r2.reload()
    assert r2.get("mensaje-de-commit").metadata.get("andromeda-review") == "pending"


@pytest.mark.parametrize("sid", sorted(ESPERADAS))
def test_suites_bien_formadas_y_validacion_congelada(sid):
    from eval import skills_gate as g
    act, cal = g.load_suites(sid)
    assert g.validate_suites(act, cal) == []
    assert g.read_lock().get(sid) == g.validation_sha(act)


def test_activacion_router_con_todas_candidatas():
    """Selección determinista con el router REAL + use_skill REAL (eval.skills_gate), con todas las candidatas a la vez."""
    from eval import skills_gate as g
    for plugins in (False, True):
        reg = _registro(plugins)
        lector = g.RouterReader(reg)
        for sid in sorted(ESPERADAS):
            act, _ = g.load_suites(sid)
            res = g.activation_suite(reg, sid, act, lector)
            for split in ("train", "validation"):
                assert res[split]["ok"], (plugins, sid, split, [c["query"] for c in res[split]["cases"]
                                                                if c["activated"] != c["should_activate"]])
                assert res[split]["fp"] == 0, (plugins, sid, split)


def test_no_rompen_la_activacion_de_las_demas():
    from app.skills.evaluate import activation, load
    for plugins in (False, True):
        reg = _registro(plugins)
        for f in sorted(EVALS.glob("*.jsonl")):
            r = activation(reg, f.stem, load(f.stem))
            assert r["activacion_correcta"] == 1.0, (plugins, r)


def test_router_gate_cli_activacion_completa(tmp_path, monkeypatch):
    from eval import skills_gate as g
    monkeypatch.setattr(g, "RESULTS", tmp_path)
    assert g.main(["--skill", "secretos-y-env", "--reader", "router"]) == 1     # sin modelo la calidad no se ejecuta: no aprueba
    res = json.loads(next(tmp_path.glob("skills-gate-secretos-y-env-*.json")).read_text(encoding="utf-8"))
    assert res["activation"]["train"]["accuracy"] == 1.0 and res["activation"]["validation"]["accuracy"] == 1.0
    assert res["gate"]["reasons"] == ["calidad: sin modelo: suite de calidad no ejecutada"] and res["real"] is False


def test_mejoras_en_skills_existentes():
    # Plugins propios: lint estricto con plantilla y sin avisos (todas dicen CUÁNDO usarse).
    for md in (ROOT / "config/plugins").glob("*/skills/*/SKILL.md"):
        if md.parts[-4] != "claude":
            assert lint.lint_folder(md.parent, strict=True, plantilla=True) == [], md.parent.name
    # Se pisaban: los formatos (docx/xlsx/pptx) son de crear-*; el plugin «documentos» (activo por defecto) redacta contenido.
    for nombre, fuera in (("documento-word", {"docx", "word"}), ("hoja-de-calculo", {"xlsx", "excel"}), ("presentacion", {"pptx", "powerpoint"})):
        md = next((ROOT / "config/plugins/documentos/skills").glob(f"{nombre}/SKILL.md"))
        sk = spec.parse_skill_file(md).skill
        assert not fuera & set(sk["triggers"].lower().split()), nombre
    cr = spec.parse_skill_file(CFG / "code-review/SKILL.md").skill
    tw = spec.parse_skill_file(CFG / "technical-writing/SKILL.md").skill
    assert "commit" not in cr["triggers"].split() and "changelog" not in tw["triggers"].split()
    # investigacion-profunda-local: la descripción ya no contradice al cuerpo (usa web con red; sin red, documentos locales).
    ipl = spec.parse_skill_file(CFG / "investigacion-profunda-local/SKILL.md").skill
    assert "sin red, trabaja solo con los documentos locales" in ipl["description"] and "search_docs" in ipl["body"]
    assert ipl["metadata"].get("andromeda-auto") == "false"
