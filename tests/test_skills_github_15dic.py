"""Skills ronda 5 (15-dic): diez skills de repositorios de GitHub con licencia MIT, reescritas para Andromeda en
config/skills/adaptadas/ (cloudflare/security-audit-skill, mattpocock/skills, addyosmani/agent-skills, juliusbrussee/caveman,
blader/humanizer). Mismo listón que las rondas anteriores más niveles por modelo (skills/depth.py).
"""
import json
import re
import sys
from pathlib import Path

import pytest

from app.skills import depth, lint, policy, spec
from app.skills.loader import SkillRegistry, file_sha

ROOT = Path(__file__).resolve().parents[1]
CFG, ADAP, PLUG, EVALS = ROOT / "config/skills", ROOT / "config/skills/adaptadas", ROOT / "config/plugins", ROOT / "eval/skills"
ORIGENES = {
    "interrogar-un-plan": "mattpocock/skills", "escribir-para-agentes": "mattpocock/skills",
    "mejorar-arquitectura-del-codigo": "mattpocock/skills",
    "revision-adversarial": "addyosmani/agent-skills", "accesibilidad-web": "addyosmani/agent-skills",
    "retirada-y-migracion": "addyosmani/agent-skills", "instrumentar-observabilidad": "addyosmani/agent-skills",
    "modo-conciso": "juliusbrussee/caveman", "naturalizar-texto": "blader/humanizer",
}
NUEVAS = sorted(ORIGENES)
FN_PREVIOS = {"diseno-esquema-bd", "plan-en-archivos", "tdd-rojo-verde"}     # ya fallaban antes de la ronda 4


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
    from app.agent.skill_tools import register_skill_tools
    from app.agent.tools import ToolRegistry
    r = ToolRegistry()
    register_skill_tools(r)
    return set(registro_completo()._tools) | set(r._tools)


def test_inventario():
    assert set(NUEVAS) <= _ids(ADAP)
    todos = [*_ids(CFG), *_ids(ADAP), *_ids(CFG / "llm"), *[s for d, _ in _plugin_dirs() for s in _ids(d)]]
    assert len(todos) == len(set(todos))


@pytest.mark.parametrize("sid", NUEVAS)
def test_carga_lint_niveles_y_sin_red(sid):
    d = ADAP / sid
    r = spec.parse_skill_file(d / "SKILL.md")
    assert r.ok and not r.skill["legacy"] and not r.warnings, (sid, r.errors, r.warnings)
    sk = r.skill
    assert re.search(r"Úsala cuando", sk["description"]) and len(sk["description"]) <= 1024
    assert lint.lint_folder(d, strict=True, plantilla=True) == []
    tok = {n: spec.est_tokens(depth.select_body(sk["body"], n)) for n in depth.NIVELES}
    assert tok["compacto"] <= 220 and 380 <= tok["estandar"] <= 620 and tok["estandar"] < tok["completo"] <= lint.BODY_TOKENS_WARN, tok
    assert "## Ejemplo" in sk["body"] and len(sk["triggers"].split()) >= 10 and sk["metadata"].get("andromeda-invocation") == "both"
    assert not any(p.is_symlink() for p in d.rglob("*")) and {p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file()} == {"SKILL.md", "assets/casos.json", "references/criterio.md"}
    raw = (d / "SKILL.md").read_text(encoding="utf-8")
    assert not re.search(r"https?://|www\.", raw) and "!`" not in raw
    reg = _registro()
    assert reg.get(sid).metadata.get("andromeda-network") == "none" and policy.effective_network(reg.get(sid)) == []


def test_solo_herramientas_que_existen_y_sin_permisos_de_mas():
    reales = _herramientas_reales()
    prohibidas = {"fetch_url", "web_search", "delete", "move", "subagent_run", "apply_patch"}
    for sid in NUEVAS:
        sk = spec.parse_skill_file(ADAP / sid / "SKILL.md").skill
        assert sk["allowed_tools"] and set(sk["allowed_tools"]) <= reales and not prohibidas & set(sk["allowed_tools"]), sid
        for tok in re.findall(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`", sk["body"]):
            assert tok in reales and tok in sk["allowed_tools"], (sid, tok)


def test_atribucion_y_procedencia():
    sys.path.insert(0, str(ROOT / "scripts"))
    import skills_catalog as sc
    notice = (ADAP / "NOTICE.md").read_text(encoding="utf-8")
    assert "Permission is hereby granted" in notice
    for sid, repo in ORIGENES.items():
        m = spec.parse_skill_file(ADAP / sid / "SKILL.md").skill["metadata"]
        assert m["upstream-repo"] == repo and m["upstream-license"] == "MIT" and re.fullmatch(r"[0-9a-f]{40}", m["upstream-commit"])
        assert m["upstream-path"] and m["upstream-author"] and "no es copia literal" in m["upstream-adaptation"]
        assert f"https://github.com/{repo}" in notice and m["upstream-commit"] in notice and sid in notice
    data = sc.build_adaptadas()
    assert sc.adaptadas_ok(data) == [] and json.loads((ADAP / "PROCEDENCIA.json").read_text(encoding="utf-8")) == data
    for sid in NUEVAS:
        assert data["skills"][sid]["sha256"] == file_sha(ADAP / sid / "SKILL.md")
    cat = (ROOT / "docs/catalogo-skills.md").read_text(encoding="utf-8")
    assert all(f"`{s}`" in cat for s in NUEVAS)


def test_pendientes_hasta_gate():
    reg = _registro(plugins=False, todas=False)
    for sid in NUEVAS:
        sk = reg.get(sid)
        assert sk.metadata.get("andromeda-review") == "pending" and not policy.model_may_invoke(sk), sid
        assert reg.resolve(f"/{sid} hola")[0].id == sid


@pytest.mark.parametrize("sid", NUEVAS)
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
    for sid in NUEVAS:
        act, _ = g.load_suites(sid)
        res = g.activation_suite(reg, sid, act, lector)
        for split in ("train", "validation"):
            mal = [c["query"] for c in res[split]["cases"] if c["activated"] != c["should_activate"]]
            assert res[split]["accuracy"] == 1.0 and res[split]["fp"] == 0, (plugins, sid, split, mal)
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


@pytest.mark.parametrize("plugins", [True, False])
def test_las_de_siempre_siguen_al_100(plugins):
    from app.skills.evaluate import activation, load
    reg = _registro(plugins=plugins)
    for f in sorted(EVALS.glob("*.jsonl")):
        assert activation(reg, f.stem, load(f.stem))["activacion_correcta"] == 1.0, (plugins, f.stem)
