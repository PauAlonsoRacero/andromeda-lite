"""Skills ronda 6 (15-dic): doce skills a partir de los zips de repositorios de skills que pasó Pau. Replican la estructura de las
skills de referencia: SKILL.md corto + references/ que se leen bajo demanda con skill_resource.
- Plugin «diseno-y-comunicacion» (5 propias, inspiradas en anthropics/skills, Apache-2.0).
- Plugin «ingenieria-de-producto» (6 adaptadas MIT de mattpocock/skills y addyosmani/agent-skills).
- «estimar-memoria-de-modelo» en «metodos-de-trabajo» (propia, inspirada en huggingface/skills hf-mem, Apache-2.0).
"""
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

from app.agent.skill_tools import RESOURCE_TOKENS, record_loaded, register_skill_tools
from app.agent.tools import ToolContext, ToolRegistry
from app.core.workspace import Workspace
from app.skills import depth, lint, policy, spec
from app.skills.loader import SkillRegistry

ROOT = Path(__file__).resolve().parents[1]
CFG, ADAP, PLUG, EVALS = ROOT / "config/skills", ROOT / "config/skills/adaptadas", ROOT / "config/plugins", ROOT / "eval/skills"
PLUGINS = {
    "diseno-y-comunicacion": ["arte-generativo", "comunicacion-interna", "direccion-visual", "segunda-mirada", "temas-visuales"],
    "ingenieria-de-producto": ["contrato-de-calidad", "cortes-verticales", "entrega-incremental", "modelado-de-dominio",
                               "prototipo-desechable", "triaje-de-issues"],
    "metodos-de-trabajo": ["estimar-memoria-de-modelo"],
}
NUEVAS = {s: p for p, ss in PLUGINS.items() for s in ss}
ADAPTADAS = {"contrato-de-calidad": "addyosmani/agent-skills", "entrega-incremental": "addyosmani/agent-skills",
             "cortes-verticales": "mattpocock/skills", "modelado-de-dominio": "mattpocock/skills",
             "prototipo-desechable": "mattpocock/skills", "triaje-de-issues": "mattpocock/skills"}
FN_PREVIOS = {"diseno-esquema-bd", "plan-en-archivos", "tdd-rojo-verde"}     # ya fallaban antes de la ronda 4


def _dir(sid):
    return PLUG / NUEVAS[sid] / "skills" / sid


def _plugin_dirs():
    return [(p / "skills", p.name) for p in sorted(PLUG.iterdir()) if p.name != "claude" and (p / "skills").is_dir()]


def _ids(d):
    return {p.name for p in d.iterdir() if (p / "SKILL.md").is_file()}


def _registro(plugins=True, todas=True):
    reg = SkillRegistry(CFG)
    if todas:
        reg.candidates = _ids(ADAP) | _ids(CFG / "llm") | {s for d, _ in _plugin_dirs() for s in _ids(d)}
    if plugins:
        reg.set_extra_dirs(_plugin_dirs())
    reg.reload()
    return reg


def _herramientas_reales():
    from app.agent.permission_matrix import registro_completo
    r = ToolRegistry()
    register_skill_tools(r)
    return set(registro_completo()._tools) | set(r._tools)


def test_plugins_apagados_con_gate_y_atribucion():
    for pid in ("diseno-y-comunicacion", "ingenieria-de-producto"):
        man = yaml.safe_load((PLUG / pid / "plugin.yaml").read_text(encoding="utf-8"))
        assert man["id"] == pid and man["default_enabled"] is False and man["license"] == "MIT"
        assert json.loads((PLUG / pid / "skills/gate.json").read_text(encoding="utf-8")) == {}
        assert _ids(PLUG / pid / "skills") == set(PLUGINS[pid])
    todos = [*_ids(CFG), *_ids(ADAP), *_ids(CFG / "llm"), *[s for d, _ in _plugin_dirs() for s in _ids(d)]]
    assert len(todos) == len(set(todos))


@pytest.mark.parametrize("sid", sorted(NUEVAS))
def test_carga_lint_niveles_y_recursos(sid):
    d = _dir(sid)
    r = spec.parse_skill_file(d / "SKILL.md")
    assert r.ok and not r.warnings, (sid, r.errors, r.warnings)
    sk = r.skill
    assert "Úsala cuando" in sk["description"] and len(sk["description"]) <= 1024
    assert lint.lint_folder(d, strict=True, plantilla=True) == []
    tok = {n: spec.est_tokens(depth.select_body(sk["body"], n)) for n in depth.NIVELES}
    assert tok["compacto"] <= 230 and 450 <= tok["estandar"] <= 650 and tok["estandar"] < tok["completo"] <= lint.BODY_TOKENS_WARN, tok
    assert "## Ejemplo" in sk["body"] and len(sk["triggers"].split()) >= 10 and sk["metadata"].get("andromeda-invocation") == "both"
    assert sk["metadata"].get("andromeda-modes") == "code, chat" and sk["metadata"].get("andromeda-network") == "none"
    # Estructura de las skills de referencia: SKILL.md + references/*.md, cada recurso citado en el cuerpo y legible entero
    archivos = sorted(p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file())
    assert not any(p.is_symlink() for p in d.rglob("*"))
    refs = [a for a in archivos if a != "SKILL.md"]
    assert refs and all(re.fullmatch(r"references/[a-z0-9-]+\.md", a) for a in refs), archivos
    for a in refs:
        assert f"`{a}`" in sk["body"], (sid, a)
        assert spec.est_tokens((d / a).read_text(encoding="utf-8")) <= RESOURCE_TOKENS, (sid, a)
    raw = "".join((d / a).read_text(encoding="utf-8") for a in archivos)
    assert not re.search(r"https?://|www\.", raw) and "!`" not in raw


def test_solo_herramientas_que_existen_y_sin_permisos_de_mas():
    reales = _herramientas_reales()
    prohibidas = {"fetch_url", "web_search", "delete", "move", "subagent_run", "apply_patch"}
    for sid in NUEVAS:
        sk = spec.parse_skill_file(_dir(sid) / "SKILL.md").skill
        assert "skill_resource" in sk["allowed_tools"], sid
        assert set(sk["allowed_tools"]) <= reales and not prohibidas & set(sk["allowed_tools"]), sid
        for tok in re.findall(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`", sk["body"]):
            assert tok in reales and tok in sk["allowed_tools"], (sid, tok)


def test_atribucion_y_procedencia():
    sys.path.insert(0, str(ROOT / "scripts"))
    import skills_catalog as sc
    for pid, ids in PLUGINS.items():
        notice = (PLUG / pid / "NOTICE.md").read_text(encoding="utf-8")
        data = sc.build_plugin(PLUG / pid)
        assert sc.plugin_ok(data) == [] and json.loads((PLUG / pid / "PROCEDENCIA.json").read_text(encoding="utf-8")) == data
        for sid in ids:
            m = spec.parse_skill_file(_dir(sid) / "SKILL.md").skill["metadata"]
            assert sid in notice
            if sid in ADAPTADAS:
                assert m["upstream-repo"] == ADAPTADAS[sid] and m["upstream-license"] == "MIT"
                assert re.fullmatch(r"[0-9a-f]{40}", m["upstream-commit"]) and m["upstream-commit"] in notice
                assert "no es copia literal" in m["upstream-adaptation"] and "Permission is hereby granted" in notice
            else:
                assert m["andromeda-authorship"].startswith("propia") and "Apache-2.0" in m["andromeda-inspiration"]
                assert "texto propio" in m["andromeda-inspiration"] and "upstream-repo" not in m
    cat = (ROOT / "docs/catalogo-skills.md").read_text(encoding="utf-8")
    assert all(f"`{s}`" in cat for s in NUEVAS)


def test_pendientes_hasta_gate_pero_con_recursos_si_las_lanza_la_persona(tmp_path):
    reg = _registro(plugins=True, todas=False)
    tools = ToolRegistry()
    register_skill_tools(tools)
    for sid in NUEVAS:
        sk = reg.get(sid)
        assert sk.metadata.get("andromeda-review") == "pending" and not policy.model_may_invoke(sk), sid
        assert reg.resolve(f"/{sid} hola")[0].id == sid
        ctx = ToolContext(workspace=Workspace(tmp_path), extra={"skill_registry": reg})
        record_loaded(ctx, sid, "explicit")
        ref = next(p for p in (_dir(sid) / "references").iterdir())
        texto = tools.call("skill_resource", {"name": sid, "file": f"references/{ref.name}"}, ctx)
        assert ref.read_text(encoding="utf-8").strip()[:60] in texto and "[recortado a" not in texto


@pytest.mark.parametrize("sid", sorted(NUEVAS))
def test_suites_y_validacion_congelada(sid):
    from eval import skills_gate as g
    act, cal = g.load_suites(sid)
    assert g.validate_suites(act, cal) == []
    assert sum(c["should_activate"] for c in act["train"] + act["validation"]) == 10
    assert len(act["train"] + act["validation"]) == 19 and len(cal["evals"]) >= 2
    assert g.read_lock().get(sid) == g.validation_sha(act)


@pytest.mark.parametrize("plugins", [True, False])
def test_activacion_sin_robar_a_las_demas(plugins):
    from eval import skills_gate as g
    reg = _registro(plugins=plugins)
    lector = g.RouterReader(reg)
    if plugins:
        for sid in NUEVAS:
            act, _ = g.load_suites(sid)
            res = g.activation_suite(reg, sid, act, lector)
            for split in ("train", "validation"):
                mal = [c["query"] for c in res[split]["cases"] if c["activated"] != c["should_activate"]]
                assert res[split]["accuracy"] == 1.0 and res[split]["fp"] == 0, (sid, split, mal)
    previas = (_ids(ADAP) | ({s for d, _ in _plugin_dirs() for s in _ids(d)} if plugins else set())) - set(NUEVAS)
    for sid in sorted(previas):
        if not (EVALS / sid / "activacion.json").is_file():
            continue
        act, _ = g.load_suites(sid)
        res = g.activation_suite(reg, sid, act, lector)
        casos = [c for s in ("train", "validation") for c in res[s]["cases"]]
        assert not [c["query"] for c in casos if c["activated"] and not c["should_activate"]], (plugins, sid)
        if sid not in FN_PREVIOS:
            assert not [c["query"] for c in casos if c["should_activate"] and not c["activated"]], (plugins, sid)
