"""Skills ronda 4 (15-dic): plugin de fábrica «metodos-de-trabajo» con 7 skills propias inspiradas en skills públicas de Anthropic
(Apache-2.0, texto propio) y mejora de las 13 skills base con niveles (versión compacta / ampliación, ver skills/depth.py).

Comprueba: carga y lint estricto con plantilla; tamaño por nivel; sin enlaces, scripts ni red; solo herramientas reales;
autoría propia con la inspiración citada (NOTICE.md + PROCEDENCIA.json); pendientes hasta gate; suites con validación congelada;
activación determinista con TODAS las candidatas sin falsos positivos ni robar activaciones a las demás; plugin que carga, viene
apagado y sin conectores; y las 13 base con ejemplo y niveles.
"""
import json
import re
import sys
from pathlib import Path

import pytest

from app import plugins as P
from app.skills import depth, lint, policy, spec
from app.skills.loader import SkillRegistry, file_sha
from app.skills.plugin_spec import validate_plugin

ROOT = Path(__file__).resolve().parents[1]
CFG, ADAP, PLUG, EVALS = ROOT / "config/skills", ROOT / "config/skills/adaptadas", ROOT / "config/plugins", ROOT / "eval/skills"
PID = "metodos-de-trabajo"
NUEVAS = sorted({"trabajar-con-pdf", "coescribir-documento", "simplificar-codigo", "desarrollo-de-funcionalidad",
                 "instrucciones-del-proyecto", "demostracion-matematica", "probar-app-web"})
BASE_MEJORADAS = sorted({"code-review", "debugging", "test-writing", "refactoring", "sql-optimization", "api-design",
                         "incident-response", "technical-writing", "data-analysis", "learning", "resumen-de-documento",
                         "redaccion-de-correo", "investigacion-profunda", "crear-skill"})
# Activaciones que ya fallaban ANTES de esta ronda (mismo resultado en la copia de partida): no las causa este cambio.
FN_PREVIOS = {"diseno-esquema-bd", "plan-en-archivos", "tdd-rojo-verde"}
# Ronda 6 (15-dic): el plugin gana una skill con references/ (sus pruebas están en test_skills_zips_15dic.py).
RONDA6 = {"estimar-memoria-de-modelo"}


def _dir(sid):
    return PLUG / PID / "skills" / sid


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
    return set(registro_completo()._tools) | set(r._tools) | {"skill_script"}      # solo se registra con comandos y aislamiento


def test_inventario_e_ids_unicos():
    assert _ids(PLUG / PID / "skills") == set(NUEVAS) | RONDA6
    todos = [*_ids(CFG), *_ids(ADAP), *_ids(CFG / "llm"), *[s for d, _ in _plugin_dirs() for s in _ids(d)]]
    assert len(todos) == len(set(todos)), "ids de skill únicos en todo el catálogo propio"


@pytest.mark.parametrize("sid", NUEVAS)
def test_carga_lint_y_niveles(sid):
    r = spec.parse_skill_file(_dir(sid) / "SKILL.md")
    assert r.ok and not r.skill["legacy"] and not r.warnings, (sid, r.errors, r.warnings)
    sk = r.skill
    assert re.search(r"Úsala (cuando|antes)", sk["description"]) and len(sk["description"]) <= 1024
    assert lint.lint_folder(_dir(sid), strict=True, plantilla=True) == []
    cuerpo = sk["body"]
    assert depth.has_levels(cuerpo)
    tok = {n: spec.est_tokens(depth.select_body(cuerpo, n)) for n in depth.NIVELES}
    assert tok["compacto"] <= 220 and 380 <= tok["estandar"] <= 620 and tok["estandar"] < tok["completo"] <= lint.BODY_TOKENS_WARN, tok
    assert "## Ejemplo" in cuerpo and sk["metadata"].get("andromeda-display-name")
    assert len(sk["triggers"].split()) >= 10 and sk["metadata"].get("andromeda-invocation") == "both"


@pytest.mark.parametrize("sid", NUEVAS)
def test_sin_enlaces_ni_scripts_ni_red(sid):
    d = _dir(sid)
    archivos = list(d.rglob("*"))
    assert not any(p.is_symlink() for p in [d, *archivos]) and {p.relative_to(d).as_posix() for p in archivos if p.is_file()} == {"SKILL.md", "assets/casos.json", "references/criterio.md"}
    raw = (d / "SKILL.md").read_text(encoding="utf-8")
    assert not re.search(r"https?://|www\.", raw) and "!`" not in raw
    sk = _registro().get(sid)
    assert sk.metadata.get("andromeda-network") == "none" and policy.effective_network(sk) == []
    assert not {"fetch_url", "web_search"} & set(sk.allowed_tools)


def test_solo_herramientas_que_existen():
    reales = _herramientas_reales()
    prohibidas = {"fetch_url", "web_search", "delete", "move", "subagent_run", "apply_patch"}
    for sid in NUEVAS:
        sk = spec.parse_skill_file(_dir(sid) / "SKILL.md").skill
        assert sk["allowed_tools"] and set(sk["allowed_tools"]) <= reales, (sid, set(sk["allowed_tools"]) - reales)
        assert not prohibidas & set(sk["allowed_tools"]), sid
        for tok in re.findall(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`", sk["body"]):
            assert tok in reales and tok in sk["allowed_tools"], (sid, tok)


def test_autoria_inspiracion_y_procedencia():
    sys.path.insert(0, str(ROOT / "scripts"))
    import skills_catalog as sc
    notice = (PLUG / PID / "NOTICE.md").read_text(encoding="utf-8")
    assert "Apache" in notice and "anthropics/skills" in notice and "anthropics/claude-plugins-official" in notice
    for sid in NUEVAS:
        sk = spec.parse_skill_file(_dir(sid) / "SKILL.md").skill
        m = sk["metadata"]
        assert sk["license"] == "MIT" and "upstream-repo" not in m
        assert m.get("andromeda-authorship", "").startswith("propia")
        insp = m.get("andromeda-inspiration", "")
        assert re.match(r"anthropics/(skills|claude-plugins-official), ", insp) and "Apache-2.0" in insp, sid
        assert sid in notice
    d = PLUG / PID
    pd = sc.build_plugin(d)
    assert sc.plugin_ok(pd) == [] and json.loads((d / "PROCEDENCIA.json").read_text(encoding="utf-8")) == pd
    for sid, v in pd["skills"].items():
        assert v["sha256"] == file_sha(d / "skills" / sid / "SKILL.md") and v["evaluacion_casos"] >= 19 and v["red"] == "none"
        assert v["origen"] == "andromeda"
    assert PID in {x.name for x in sc.plugins_con_gate()}
    cat = (ROOT / "docs/catalogo-skills.md").read_text(encoding="utf-8")
    assert all(f"`{s}`" in cat for s in NUEVAS) and f"`{PID}`" in cat
    assert PID in (ROOT / "docs/guia-plugins-y-skills.md").read_text(encoding="utf-8")


def test_pendientes_hasta_gate():
    reg = _registro(plugins=True, todas=False)
    for sid in NUEVAS:
        sk = reg.get(sid)
        assert sk.metadata.get("andromeda-review") == "pending" and not policy.model_may_invoke(sk), sid
        assert reg.resolve(f"/{sid} hola")[0].id == sid
    assert json.loads((PLUG / PID / "skills/gate.json").read_text(encoding="utf-8")) == {}


@pytest.mark.parametrize("sid", NUEVAS)
def test_suites_y_validacion_congelada(sid):
    from eval import skills_gate as g
    act, cal = g.load_suites(sid)
    assert g.validate_suites(act, cal) == []
    assert sum(c["should_activate"] for c in act["train"] + act["validation"]) == 10
    assert len(act["train"] + act["validation"]) == 19 and len(cal["evals"]) >= 2
    assert g.read_lock().get(sid) == g.validation_sha(act)


@pytest.mark.parametrize("plugins", [True, False])
def test_activacion_con_todas_las_candidatas(plugins):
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
    previas = sorted((_ids(ADAP) | {s for d, _ in _plugin_dirs() for s in _ids(d)}) - set(NUEVAS) if plugins else _ids(ADAP))
    for sid in previas:
        if not (EVALS / sid / "activacion.json").is_file():
            continue
        act, _ = g.load_suites(sid)
        res = g.activation_suite(reg, sid, act, lector)
        casos = [c for s in ("train", "validation") for c in res[s]["cases"]]
        assert not [c["query"] for c in casos if c["activated"] and not c["should_activate"]], (plugins, sid)
        if sid not in FN_PREVIOS:          # las nuevas no roban activaciones que antes funcionaban
            assert not [c["query"] for c in casos if c["should_activate"] and not c["activated"]], (plugins, sid)


@pytest.mark.parametrize("plugins", [True, False])
def test_las_de_siempre_siguen_al_100(plugins):
    from app.skills.evaluate import activation, load
    reg = _registro(plugins=plugins)
    for f in sorted(EVALS.glob("*.jsonl")):
        r = activation(reg, f.stem, load(f.stem))
        assert r["activacion_correcta"] == 1.0, (plugins, f.stem, r)


def test_plugin_carga_viene_apagado_y_sin_conectores(tmp_path):
    cat = {p["id"]: p for p in P.catalog(PLUG)}
    assert not P.catalog_errors()
    p = cat[PID]
    assert set(p["skills"]) == set(NUEVAS) | RONDA6 and p["format"] == "andromeda"
    assert p["default_enabled"] is False and p["connectors"] == [] and p["cli"] == []
    v = validate_plugin(PLUG / PID)
    assert v["ok"] and not v["errors"] and not v["warnings"], v
    datos = tmp_path / "datos"
    assert PID not in {d[1] for d in P.enabled_skill_dirs(PLUG, datos)}
    P.save_state(datos, {PID: {"enabled": True}})
    assert PID in {d[1] for d in P.enabled_skill_dirs(PLUG, datos)}


@pytest.mark.parametrize("sid", BASE_MEJORADAS)
def test_base_mejoradas_con_ejemplo_y_niveles(sid):
    d = CFG / sid
    sk = spec.parse_skill_file(d / "SKILL.md").skill
    assert lint.lint_folder(d, strict=True, plantilla=True) == []
    assert "## Ejemplo" in sk["body"] and depth.has_levels(sk["body"])
    tok = {n: spec.est_tokens(depth.select_body(sk["body"], n)) for n in depth.NIVELES}
    assert tok["compacto"] < tok["estandar"] < tok["completo"] <= lint.BODY_TOKENS_WARN, (sid, tok)
    reales = _herramientas_reales()
    for t in re.findall(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`", sk["body"]):
        assert t in reales, (sid, t)
