"""Skills y plugins con enfoque de EMPRESA (01-dic, ronda 3).

Petición de Pau: «los plugins y skills hay que orientarlos a un entorno profesional y de empresa». Cambios: el plugin
`estudio-asir` (simulacros, memorias de prácticas, prácticas de laboratorio) se retira y sus skills se reescriben como
`evaluacion-de-competencias` (formacion-y-capacitacion), `informe-tecnico-de-implantacion` y `escritura-es-ca`
(documentacion-corporativa) y `entorno-de-preproduccion` (sysadmin-ciberseguridad); `rgpd-lopdgdd` y `ens-cumplimiento` pasan a
`gobierno-it-y-cumplimiento`. Seis plugins nuevos, desactivados por defecto y con gate: gobierno-it-y-cumplimiento, operaciones-it,
oficina-de-proyectos, documentacion-corporativa, datos-y-negocio y formacion-y-capacitacion.

Comprueba: carga y lint estricto con plantilla; sin enlaces, scripts ni red; solo herramientas reales; atribución (NOTICE.md +
PROCEDENCIA.json); pendientes hasta gate; suites con validación congelada; activación determinista con TODAS las candidatas a la
vez sin falsos positivos ni romper las de siempre; plugins que cargan, vienen apagados y sin conectores; y el tono profesional.
"""
import json
import re
import sys
from pathlib import Path

import pytest

from app import plugins as P
from app.skills import lint, policy, spec
from app.skills.loader import SkillRegistry, file_sha
from app.skills.plugin_spec import validate_plugin

ROOT = Path(__file__).resolve().parents[1]
CFG, ADAP, PLUG, EVALS = ROOT / "config/skills", ROOT / "config/skills/adaptadas", ROOT / "config/plugins", ROOT / "eval/skills"
PLUGINS = {
    "gobierno-it-y-cumplimiento": {"sgsi-iso27001", "nis2-preparacion", "analisis-de-riesgos", "auditoria-interna",
                                   "gestion-de-proveedores", "rgpd-lopdgdd", "ens-cumplimiento"},
    "operaciones-it": {"gestion-de-incidencias", "gestion-de-cambios-cab", "postmortem-sin-culpables", "acuerdos-de-servicio-sla",
                       "continuidad-y-dr"},
    "oficina-de-proyectos": {"acta-de-constitucion-proyecto", "informe-de-estado-a-direccion", "registro-de-riesgos-proyecto"},
    "documentacion-corporativa": {"procedimiento-normalizado-sop", "politica-corporativa", "acta-formal-de-reunion",
                                  "informe-ejecutivo", "informe-tecnico-de-implantacion", "propuesta-comercial",
                                  "respuesta-a-licitacion", "escritura-es-ca"},
    "datos-y-negocio": {"definicion-de-kpis", "informe-de-negocio", "analisis-financiero-basico", "forecast-y-presupuesto"},
    "formacion-y-capacitacion": {"evaluacion-de-competencias", "onboarding-de-empleados"},
}
EXTRA_SYS = {"entorno-de-preproduccion"}                       # nueva en sysadmin-ciberseguridad
YA_EXISTIAN = {"rgpd-lopdgdd", "ens-cumplimiento"}           # movidas, no reescritas (ronda 2)
NUEVAS = sorted({s for ss in PLUGINS.values() for s in ss} - YA_EXISTIAN | EXTRA_SYS)
UBIC = {s: p for p, ss in PLUGINS.items() for s in ss} | {s: "sysadmin-ciberseguridad" for s in EXTRA_SYS}
PERMISIVAS = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "CC0-1.0"}
ESTUDIANTE = re.compile(r"memoria de prácticas|simulacro|práctica de laboratorio|prácticas de laboratorio|\bestudiante|\balumn|\basir\b|\bexamen\b",
                        re.I)


def _dir(sid):
    return PLUG / UBIC[sid] / "skills" / sid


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


def test_inventario_reubicacion_y_renombrados():
    assert len(NUEVAS) >= 15
    for p, ss in PLUGINS.items():
        assert _ids(PLUG / p / "skills") == ss, p
    assert EXTRA_SYS <= _ids(PLUG / "sysadmin-ciberseguridad/skills")
    assert not (PLUG / "estudio-asir").exists(), "el plugin de estudio se retiró (movido a _to_delete/)"
    viejos = {"simulacro-de-examen", "memoria-de-practicas", "practica-de-laboratorio"}
    assert not any((PLUG / p / "skills" / v).exists() for p in PLUGINS for v in viejos) and not any((EVALS / v).exists() for v in viejos)
    assert not {"rgpd-lopdgdd", "ens-cumplimiento"} & _ids(PLUG / "sysadmin-ciberseguridad/skills")
    todos = [*_ids(CFG), *_ids(ADAP), *_ids(CFG / "llm"), *[s for d, _ in _plugin_dirs() for s in _ids(d)]]
    assert len(todos) == len(set(todos)), "ids de skill únicos en todo el catálogo propio"


@pytest.mark.parametrize("sid", NUEVAS)
def test_carga_lint_y_tono_profesional(sid):
    r = spec.parse_skill_file(_dir(sid) / "SKILL.md")
    assert r.ok and not r.skill["legacy"] and not r.warnings, (sid, r.errors, r.warnings)
    sk = r.skill
    assert re.search(r"Úsala (cuando|antes)", sk["description"]) and len(sk["description"]) <= 1024
    assert lint.lint_folder(_dir(sid), strict=True, plantilla=True) == []
    assert 380 <= spec.est_tokens(sk["body"]) <= 620
    assert "## Ejemplo" in sk["body"] and sk["metadata"].get("andromeda-display-name")
    assert len(sk["triggers"].split()) >= 10 and sk["metadata"].get("andromeda-invocation") == "both"
    texto = (_dir(sid) / "SKILL.md").read_text(encoding="utf-8")
    assert not ESTUDIANTE.search(texto), (sid, ESTUDIANTE.search(texto).group(0))
    # Enfoque de empresa: responsabilidad, trazabilidad o confidencialidad explícitas en el cuerpo.
    assert re.search(r"(?i)responsable|aprob|evidencia|confiden|supuesto|propietario|local", sk["body"]), sid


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


def test_atribucion_y_procedencia():
    sys.path.insert(0, str(ROOT / "scripts"))
    import skills_catalog as sc
    for sid in NUEVAS:
        sk = spec.parse_skill_file(_dir(sid) / "SKILL.md").skill
        m = sk["metadata"]
        assert sk["license"] in PERMISIVAS
        notice = (PLUG / UBIC[sid] / "NOTICE.md").read_text(encoding="utf-8")
        assert sid in notice
        if "upstream-repo" in m:
            assert m["upstream-repo"] == "alirezarezvani/claude-skills" and m["upstream-license"] in PERMISIVAS
            assert re.fullmatch(r"[0-9a-f]{40}", m["upstream-commit"]) and m["upstream-path"] and m["upstream-author"]
            assert "no es copia literal" in m["upstream-adaptation"]
            assert f"https://github.com/{m['upstream-repo']}" in notice and m["upstream-commit"] in notice
            assert "Permission is hereby granted" in notice
        else:
            assert m.get("andromeda-authorship", "").startswith("propia")
    for p in [*PLUGINS, "sysadmin-ciberseguridad"]:
        d = PLUG / p
        pd = sc.build_plugin(d)
        assert sc.plugin_ok(pd) == [] and json.loads((d / "PROCEDENCIA.json").read_text(encoding="utf-8")) == pd
        for sid, v in pd["skills"].items():
            assert v["sha256"] == file_sha(d / "skills" / sid / "SKILL.md") and v["evaluacion_casos"] >= 19 and v["red"] == "none"
    assert set(PLUGINS) <= {d.name for d in sc.plugins_con_gate()}
    cat = (ROOT / "docs/catalogo-skills.md").read_text(encoding="utf-8")
    assert all(f"`{s}`" in cat for s in NUEVAS) and all(f"`{p}`" in cat for p in PLUGINS)
    guia = (ROOT / "docs/guia-plugins-y-skills.md").read_text(encoding="utf-8")
    assert all(p in guia for p in PLUGINS) and "estudio-asir" in guia            # la guía documenta el renombrado


def test_pendientes_hasta_gate():
    reg = _registro(plugins=True, todas=False)
    for sid in NUEVAS:
        sk = reg.get(sid)
        assert sk.metadata.get("andromeda-review") == "pending" and not policy.model_may_invoke(sk), sid
        assert reg.resolve(f"/{sid} hola")[0].id == sid                   # «/nombre» siempre funciona
    for p in PLUGINS:
        assert json.loads((PLUG / p / "skills/gate.json").read_text(encoding="utf-8")) == {}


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
    """Router REAL con TODAS las candidatas activas a la vez (adaptadas, llm/, plugins de empresa y de rondas previas)."""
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
    previas = sorted((_ids(ADAP) | {s for d, _ in _plugin_dirs() for s in _ids(d)} - set(NUEVAS)) if plugins else _ids(ADAP))
    for sid in previas:
        if not (EVALS / sid / "activacion.json").is_file():
            continue
        act, _ = g.load_suites(sid)
        res = g.activation_suite(reg, sid, act, lector)
        assert all(res[s]["fp"] == 0 for s in ("train", "validation")), (plugins, sid, [c["query"] for s in ("train", "validation") for c in res[s]["cases"] if c["activated"] and not c["should_activate"]])


@pytest.mark.parametrize("plugins", [True, False])
def test_las_de_siempre_siguen_al_100(plugins):
    from app.skills.evaluate import activation, load
    reg = _registro(plugins=plugins)
    for f in sorted(EVALS.glob("*.jsonl")):
        r = activation(reg, f.stem, load(f.stem))
        assert r["activacion_correcta"] == 1.0, (plugins, f.stem, r)


def test_gate_cli_con_plugin(tmp_path, monkeypatch):
    from eval import skills_gate as g
    monkeypatch.setattr(g, "RESULTS", tmp_path)
    assert g.main(["--skill", "gestion-de-cambios-cab", "--plugin", "operaciones-it", "--reader", "router"]) == 1
    res = json.loads(next(tmp_path.glob("skills-gate-gestion-de-cambios-cab-*.json")).read_text(encoding="utf-8"))
    assert res["activation"]["train"]["accuracy"] == 1.0 and res["activation"]["validation"]["accuracy"] == 1.0
    assert res["gate"]["reasons"] == ["calidad: sin modelo: suite de calidad no ejecutada"] and res["real"] is False


def test_plugins_cargan_vienen_apagados_y_sin_conectores(tmp_path):
    cat = {p["id"]: p for p in P.catalog(PLUG)}
    assert not P.catalog_errors() and "estudio-asir" not in cat
    for pid, ss in PLUGINS.items():
        p = cat[pid]
        assert set(p["skills"]) == ss and p["format"] == "andromeda"
        assert p["default_enabled"] is False and p["connectors"] == [] and p["cli"] == []
        assert not ESTUDIANTE.search(p.get("description", "")) and not ESTUDIANTE.search(p.get("name", ""))
        v = validate_plugin(PLUG / pid)
        assert v["ok"] and not v["errors"] and not v["warnings"], v
        assert all(r["ok"] and not r["warnings"] for r in v["skills"].values())
    datos = tmp_path / "datos"
    assert not {d[1] for d in P.enabled_skill_dirs(PLUG, datos)} & set(PLUGINS)
    P.save_state(datos, {"operaciones-it": {"enabled": True}})
    act = {d[1] for d in P.enabled_skill_dirs(PLUG, datos)}
    assert "operaciones-it" in act and "gobierno-it-y-cumplimiento" not in act


def test_sysadmin_y_mlops_con_enfoque_de_empresa():
    for pid in ("sysadmin-ciberseguridad", "mlops-datos"):
        y = (PLUG / pid / "plugin.yaml").read_text(encoding="utf-8")
        assert not ESTUDIANTE.search(y) and re.search(r"empresa", y), pid
    for pid, ids in (("sysadmin-ciberseguridad", ["hardening-linux", "redes-y-firewall", "docker-y-compose", "kubernetes-basico"]),
                     ("mlops-datos", ["analisis-estadistico", "pipeline-de-datos", "seguimiento-de-experimentos",
                                      "evaluacion-de-modelos", "evals-de-prompts"])):
        for s in ids:
            sk = spec.parse_skill_file(PLUG / pid / "skills" / s / "SKILL.md").skill
            assert "Entorno de empresa" in sk["body"] and "producción" in sk["body"], s
            assert lint.lint_folder(PLUG / pid / "skills" / s, strict=True, plantilla=True) == []
